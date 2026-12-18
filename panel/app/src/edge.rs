//! 候选行边界阻尼：一条临界阻尼弹簧。
//!
//! 状态是位移 `x`（逻辑像素，向右为正）和速度 `v`。归一化质量为 1 时
//!
//! ```text
//! x'' + 2 ω x' + ω² (x - x_eq) = 0，ζ = 1
//! ```
//!
//! 临界阻尼是不越过失衡点的线性系统里回得最快的一档。`ω = 62` 让 8 px 的阶跃
//! 在约 80 ms 进入 0.35 px 静止带。键盘按住把平衡点放在墙（±8 px）上；松开把
//! 平衡点放回 0，速度保留。滚轮和禁用箭头给一次初速，能量刚好等于压到墙上的
//! 势能，所以约 16 ms 到峰、速度同时归零，然后被同一条弹簧拉回。
//!
//! 采样用闭式解，不随帧率改变轨迹。轨迹若会越过 ±8 px（按住接住了一次撞击），
//! 在命中时刻做非弹性约束：停在墙上、法向速度清零。连发不重置状态，只顺延松手兜底。

use std::time::{Duration, Instant};

/// 墙的位置（逻辑像素）。下一页方向为负。
const PEAK: f64 = 8.0;
/// 进入这个距离就视为停住，避免渐近尾拖着 60 fps 空转。
const SNAP: f64 = 0.35;
/// 阶跃响应在静止带边缘的速度约 17 px/s。高于它说明还在穿过原点，不能吸附。
const V_REST: f64 = 25.0;
/// 临界阻尼固有频率（rad/s）。8 px 阶跃在 80 ms 的剩余位移约 0.33 px。
const OMEGA: f64 = 62.0;
/// 按住期间若丢失抬起，过了这么久自己回弹。
/// 长于常见的按键连发延迟（约 500 ms），短到不会把偏移留在屏幕上。
pub const HOLD_LIMIT: Duration = Duration::from_millis(1200);
/// 定时器提前几毫秒触发时仍视为到期，避免来回改期。
const HOLD_SLOP: Duration = Duration::from_millis(8);

#[derive(Debug, Clone, Copy)]
pub struct EdgeDamping {
    x: f64,
    v: f64,
    /// 当前外力对应的平衡点。按住时在墙上，松开和撞击时为 0。
    eq: f64,
    last: Instant,
    /// 键盘张紧的松手兜底。重复的按住帧把它往后推。
    deadline: Option<Instant>,
    active: bool,
}

impl Default for EdgeDamping {
    fn default() -> Self {
        Self::new()
    }
}

impl EdgeDamping {
    pub fn new() -> Self {
        Self {
            x: 0.0,
            v: 0.0,
            eq: 0.0,
            last: Instant::now(),
            deadline: None,
            active: false,
        }
    }

    /// `edge`：`0` 松手，`±1` 键盘按住，`±2` 一次撞击。
    /// `motion` 为假时取消位移（系统关闭动效或高对比度）。
    pub fn signal(&mut self, edge: i8, now: Instant, motion: bool) {
        if !motion {
            self.cancel();
            return;
        }
        match clamp_edge(edge) {
            0 => self.release(now),
            dir @ (1 | -1) => self.hold(dir, now),
            dir => self.impulse(dir.signum(), now),
        }
    }

    /// 滚轮或点在禁用箭头上。进行中的阻尼不叠加，避免连击打成抖动。
    pub fn pointer(&mut self, dir: i8, now: Instant, motion: bool) -> bool {
        if !motion || dir == 0 || self.active {
            return false;
        }
        self.impulse(dir.signum(), now);
        true
    }

    /// 把状态积分到 `now` 并返回位移。进了静止带就吸附到平衡点。
    pub fn sample(&mut self, now: Instant) -> f64 {
        self.advance_to(now);
        self.x
    }

    pub fn cancel(&mut self) {
        self.x = 0.0;
        self.v = 0.0;
        self.eq = 0.0;
        self.deadline = None;
        self.active = false;
    }

    /// 还在移动（不含已经停在墙上的按住）。
    pub fn in_flight(&self) -> bool {
        self.active && !self.resting()
    }

    /// 按住、撞击或回程还没结束。收窄要等它结束，避免右缘和候选行同时横移。
    pub fn busy(&self) -> bool {
        self.active
    }

    pub fn displaced(&self, now: Instant) -> bool {
        self.predict(now).abs() >= SNAP
    }

    /// 距离松手兜底还要多久。没有键盘张紧时为 `None`。
    pub fn hold_wait(&self, now: Instant) -> Option<Duration> {
        self.deadline
            .map(|deadline| deadline.saturating_duration_since(now))
    }

    /// 兜底到期则开始回弹。提前触发返回 `false`，调用方按剩余时间改期。
    /// 返回 `true` 表示位移状态变了，需要画一帧。
    pub fn hold_due(&mut self, now: Instant, motion: bool) -> bool {
        let Some(deadline) = self.deadline else {
            return false;
        };
        if now.checked_add(HOLD_SLOP).unwrap_or(now) < deadline {
            return false;
        }
        self.deadline = None;
        if !motion {
            self.cancel();
            return true;
        }
        self.release(now);
        true
    }

    fn hold(&mut self, dir: i8, now: Instant) {
        self.advance_to(now);
        let target = peak_dx(dir);
        self.deadline = Some(now + HOLD_LIMIT);
        if self.active && (self.eq - target).abs() < 1e-9 {
            return;
        }
        self.eq = target;
        self.active = true;
        self.last = now;
    }

    fn impulse(&mut self, dir: i8, now: Instant) {
        if self.active {
            return;
        }
        // 初速使自由响应的极值恰好是墙，且到达时速度为 0。
        self.x = 0.0;
        self.v = peak_dx(dir) * OMEGA * std::f64::consts::E;
        self.eq = 0.0;
        self.deadline = None;
        self.active = true;
        self.last = now;
    }

    fn release(&mut self, now: Instant) {
        self.advance_to(now);
        if self.eq == 0.0 {
            return;
        }
        self.eq = 0.0;
        self.deadline = None;
        self.rest_if_settled();
    }

    fn advance_to(&mut self, now: Instant) {
        if !self.active {
            self.last = now;
            return;
        }
        let mut dt = now.saturating_duration_since(self.last).as_secs_f64();
        self.last = now;
        if dt <= 0.0 {
            self.rest_if_settled();
            return;
        }
        for _ in 0..3 {
            if dt <= 1e-8 {
                break;
            }
            self.absorb_outward();
            if self.resting_on_drive() {
                break;
            }
            let Some(hit) = limit_time(self.x, self.v, self.eq, dt) else {
                let (x, v) = flow(self.x, self.v, self.eq, dt);
                self.x = x;
                self.v = v;
                break;
            };
            self.x = hit.wall;
            self.v = 0.0;
            dt -= hit.at;
            if (self.x - self.eq).abs() <= 1e-6 {
                self.x = self.eq.clamp(-PEAK, PEAK);
                self.v = 0.0;
                break;
            }
        }
        self.x = self.x.clamp(-PEAK, PEAK);
        self.rest_if_settled();
    }

    fn absorb_outward(&mut self) {
        if self.x.abs() >= PEAK - 1e-8 && self.x * self.v > 0.0 {
            self.x = self.x.signum() * PEAK;
            self.v = 0.0;
        }
    }

    fn resting_on_drive(&self) -> bool {
        self.v.abs() <= 1e-8 && (self.x - self.eq).abs() <= 1e-6 && self.eq.abs() > 0.0
    }

    fn resting(&self) -> bool {
        self.v == 0.0 && (self.x - self.eq).abs() <= 1e-9
    }

    fn rest_if_settled(&mut self) {
        if (self.x - self.eq).abs() > SNAP || self.v.abs() > V_REST {
            return;
        }
        self.x = self.eq;
        self.v = 0.0;
        if self.eq == 0.0 {
            self.active = false;
            self.deadline = None;
        }
    }

    fn predict(&self, now: Instant) -> f64 {
        let mut copy = *self;
        copy.advance_to(now);
        copy.x
    }
}

fn clamp_edge(edge: i8) -> i8 {
    match edge {
        -2..=2 => edge,
        _ => 0,
    }
}

/// 下一页（`+1`）向左，上一页（`-1`）向右。
fn peak_dx(dir: i8) -> f64 {
    -(dir.signum() as f64) * PEAK
}

struct Hit {
    at: f64,
    wall: f64,
}

/// 闭式解在 `(0, dt]` 内第一次到达 ±[`PEAK`] 的时刻。到不了则为 `None`。
fn limit_time(x0: f64, v0: f64, eq: f64, dt: f64) -> Option<Hit> {
    if dt <= 1e-8 {
        return None;
    }
    let b = v0 + OMEGA * (x0 - eq);
    let mut hi = None;
    if b.abs() > 1e-9 {
        let t_star = v0 / (OMEGA * b);
        if t_star > 1e-8 && t_star <= dt + 1e-12 {
            let xs = flow(x0, v0, eq, t_star.min(dt)).0;
            if xs.abs() > PEAK + 1e-7 {
                hi = Some(t_star.min(dt));
            }
        }
    }
    let end = flow(x0, v0, eq, dt).0;
    if end.abs() > PEAK + 1e-7 {
        hi = Some(hi.map(|t| t.min(dt)).unwrap_or(dt));
    }
    let hi0 = hi?;
    let mut lo = 0.0;
    let mut hi = hi0;
    for _ in 0..32 {
        let mid = 0.5 * (lo + hi);
        if flow(x0, v0, eq, mid).0.abs() >= PEAK {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    if hi < 1e-7 {
        return None;
    }
    let wall = flow(x0, v0, eq, hi).0.signum() * PEAK;
    Some(Hit { at: hi, wall })
}

/// `x(t) = x_eq + (A + B t) e^{-ω t}`，`A = x0 - x_eq`，`B = v0 + ω A`。
fn flow(x0: f64, v0: f64, eq: f64, dt: f64) -> (f64, f64) {
    let a = x0 - eq;
    let b = v0 + OMEGA * a;
    let decay = (-OMEGA * dt).exp();
    let y = (a + b * dt) * decay;
    let v = (b - OMEGA * (a + b * dt)) * decay;
    (eq + y, v)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t0() -> Instant {
        Instant::now()
    }

    fn energy(edge: &EdgeDamping) -> f64 {
        0.5 * edge.v * edge.v + 0.5 * OMEGA * OMEGA * (edge.x - edge.eq) * (edge.x - edge.eq)
    }

    #[test]
    fn step_starts_from_rest_and_holds_without_restarting() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(1, t0, true);
        assert!(edge.sample(t0).abs() < 1e-9);
        assert!(edge.v.abs() < 1e-9);

        let mid = t0 + Duration::from_millis(40);
        let before = edge.sample(mid);
        // 40 ms 处约 -5.67。前半段在加速，不该像 ease-out 那样已经贴墙。
        assert!(before < -5.4 && before > -5.9, "{before}");
        let v_mid = edge.v;
        edge.signal(1, mid, true);
        assert!((edge.sample(mid) - before).abs() < 1e-9);
        assert!((edge.v - v_mid).abs() < 1e-9);

        let held = edge.sample(t0 + Duration::from_millis(80));
        assert!((held + PEAK).abs() < 1e-6, "{held}");
        assert!(!edge.in_flight());
        assert!(edge.busy());

        let later = t0 + Duration::from_millis(400);
        edge.signal(1, later, true);
        assert!((edge.sample(later) + PEAK).abs() < 1e-6);
        let wait = edge.hold_wait(later).unwrap();
        assert!(wait > Duration::from_millis(1100) && wait <= HOLD_LIMIT);
    }

    #[test]
    fn release_keeps_momentum_then_returns() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(1, t0, true);
        let tap = t0 + Duration::from_millis(20);
        let x = edge.sample(tap);
        let v = edge.v;
        assert!(x < -1.5 && x > -3.5, "{x}");
        assert!(v < -50.0, "{v}");
        edge.signal(0, tap, true);
        assert!((edge.x - x).abs() < 1e-9);
        assert!((edge.v - v).abs() < 1e-9);
        assert!(edge.in_flight());

        let mut prev = edge.x;
        let mut saw_further = false;
        for ms in (4..120).step_by(4) {
            let dx = edge.sample(tap + Duration::from_millis(ms));
            assert!(dx >= -PEAK - 1e-6 && dx <= 0.05, "{dx}");
            if dx < prev - 0.05 {
                saw_further = true;
            }
            prev = dx;
        }
        assert!(saw_further, "松开时速度仍朝墙，应再走一小段");
        assert!(!edge.busy());
        assert!(edge.sample(tap + Duration::from_millis(120)).abs() < 1e-9);
    }

    #[test]
    fn repress_during_release_keeps_position_and_velocity() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(-1, t0, true);
        let held_at = t0 + Duration::from_millis(80);
        assert!((edge.sample(held_at) - PEAK).abs() < 1e-6);
        edge.signal(0, held_at, true);
        let mid = held_at + Duration::from_millis(30);
        let x = edge.sample(mid);
        let v = edge.v;
        assert!(x > 0.5 && x < PEAK, "{x}");
        edge.signal(-1, mid, true);
        assert!((edge.x - x).abs() < 1e-9);
        assert!((edge.v - v).abs() < 1e-9);
        let again = edge.sample(mid + Duration::from_millis(80));
        assert!((again - PEAK).abs() < 1e-4, "{again}");
    }

    #[test]
    fn impulse_reaches_the_wall_once_and_does_not_stack() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        assert!(edge.pointer(1, t0, true));
        assert!(!edge.pointer(1, t0 + Duration::from_millis(10), true));
        let peak_at = t0 + Duration::from_secs_f64(1.0 / OMEGA);
        let peak = edge.sample(peak_at);
        assert!((peak + PEAK).abs() < 1e-4, "{peak}");
        assert!(edge.v.abs() < 1.0, "{}", edge.v);
        let done = edge.sample(t0 + Duration::from_millis(100));
        assert!(done.abs() < 1e-6, "{done}");
        assert!(!edge.busy());
        assert!(edge.pointer(-1, t0 + Duration::from_millis(100), true));
        assert!(edge.sample(t0 + Duration::from_millis(100)) >= 0.0);
    }

    #[test]
    fn protocol_oneshot_can_be_caught_by_a_hold() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(2, t0, true);
        assert!(!edge.pointer(1, t0 + Duration::from_millis(5), true));
        let at = t0 + Duration::from_millis(5);
        edge.signal(-1, at, true);
        assert!(edge.sample(at) < 0.0);
        assert!(edge.hold_wait(at).is_some());
        let settled = edge.sample(at + Duration::from_millis(160));
        assert!((settled - PEAK).abs() < 1e-4, "{settled}");
        assert!(settled.abs() <= PEAK + 1e-6);
    }

    #[test]
    fn travel_stays_inside_the_wall() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(2, t0, true);
        edge.signal(1, t0 + Duration::from_millis(5), true);
        let mut t = t0;
        for _ in 0..40 {
            t += Duration::from_millis(4);
            let x = edge.sample(t);
            assert!(x.abs() <= PEAK + 1e-4, "{x}");
        }
        assert!((edge.x + PEAK).abs() < 1e-4);

        edge.signal(0, t, true);
        for _ in 0..40 {
            t += Duration::from_millis(4);
            let x = edge.sample(t);
            assert!(x.abs() <= PEAK + 1e-4, "{x}");
            if !edge.busy() {
                break;
            }
        }
        assert!(!edge.busy());
        edge.signal(-2, t, true);
        for _ in 0..30 {
            t += Duration::from_millis(4);
            let x = edge.sample(t);
            assert!(x.abs() <= PEAK + 1e-4, "{x}");
        }
    }

    #[test]
    fn coarse_and_fine_steps_match() {
        let t0 = t0();
        let mut coarse = EdgeDamping::new();
        let mut fine = EdgeDamping::new();
        coarse.signal(1, t0, true);
        fine.signal(1, t0, true);
        let end = t0 + Duration::from_millis(64);
        let x_coarse = coarse.sample(end);
        let mut t = t0;
        for _ in 0..4 {
            t += Duration::from_millis(16);
            fine.sample(t);
        }
        assert!((x_coarse - fine.x).abs() < 1e-6, "{x_coarse} vs {}", fine.x);
        assert!(
            (coarse.v - fine.v).abs() < 1e-4,
            "{} vs {}",
            coarse.v,
            fine.v
        );
    }

    #[test]
    fn free_return_dissipates_energy() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(1, t0, true);
        let _ = edge.sample(t0 + Duration::from_millis(80));
        edge.signal(0, t0 + Duration::from_millis(80), true);
        let mut prev = energy(&edge);
        let mut t = t0 + Duration::from_millis(80);
        for _ in 0..6 {
            t += Duration::from_millis(8);
            edge.sample(t);
            let e = energy(&edge);
            assert!(e <= prev + 1e-6, "{e} > {prev}");
            prev = e;
        }
    }

    #[test]
    fn lost_release_springs_back_and_early_timer_does_not() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(1, t0, true);
        assert!(!edge.hold_due(t0 + Duration::from_millis(100), true));
        assert!((edge.sample(t0 + Duration::from_millis(80)) + PEAK).abs() < 1e-6);
        assert!(edge.hold_due(t0 + HOLD_LIMIT, true));
        assert!(edge.in_flight());
        assert!(edge.hold_wait(t0 + HOLD_LIMIT).is_none());
    }

    #[test]
    fn reduced_motion_clears_and_pointer_does_nothing() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(1, t0, true);
        edge.signal(1, t0 + Duration::from_millis(80), false);
        assert!(!edge.busy());
        assert_eq!(edge.sample(t0 + Duration::from_millis(80)), 0.0);
        assert!(!edge.pointer(1, t0, false));
        assert!(!edge.busy());
    }

    #[test]
    fn unknown_edge_is_a_release() {
        let t0 = t0();
        let mut edge = EdgeDamping::new();
        edge.signal(1, t0, true);
        let _ = edge.sample(t0 + Duration::from_millis(80));
        edge.signal(9, t0 + Duration::from_millis(80), true);
        assert!(edge.in_flight());
    }
}
