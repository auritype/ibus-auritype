//! Panel Protocol 传输：继承自 Bridge 的 SEQPACKET socket（协议 §2）。

use std::io;
use std::os::fd::{AsRawFd, FromRawFd, RawFd};
use std::os::unix::net::UnixDatagram;

use auri_panel_proto::{decode, encode, DecodeError, Msg, MAX_FRAME};

pub enum Incoming {
    Msg(Msg),
    Bad(DecodeError),
}

#[derive(Default)]
pub struct Batch {
    pub items: Vec<Incoming>,
    pub eof: bool,
}

pub struct Ipc {
    sock: UnixDatagram,
    seq: u32,
    buf: Vec<u8>,
}

impl Ipc {
    /// # Safety
    /// `fd` 必须是本进程独占的、打开的 `AF_UNIX` SEQPACKET（或 DGRAM）socket。
    pub unsafe fn from_raw_fd(fd: RawFd) -> io::Result<Self> {
        let sock = UnixDatagram::from_raw_fd(fd);
        Self::from_socket(sock)
    }

    pub fn from_socket(sock: UnixDatagram) -> io::Result<Self> {
        sock.set_nonblocking(true)?;
        Ok(Self {
            sock,
            seq: 0,
            buf: vec![0; MAX_FRAME + 1],
        })
    }

    pub fn fd(&self) -> RawFd {
        self.sock.as_raw_fd()
    }

    /// 读空当前可读的全部报文。SEQPACKET 读到 0 字节即对端关闭。
    pub fn recv_batch(&mut self) -> Batch {
        let mut batch = Batch::default();
        loop {
            match self.sock.recv(&mut self.buf) {
                Ok(0) => {
                    batch.eof = true;
                    break;
                }
                Ok(n) => batch.items.push(match decode(&self.buf[..n]) {
                    Ok((_, msg)) => Incoming::Msg(msg),
                    Err(e) => Incoming::Bad(e),
                }),
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => {
                    crate::info!("ipc recv: {e}");
                    batch.eof = true;
                    break;
                }
            }
        }
        batch
    }

    /// 非阻塞发送；对端忙时丢弃（上行消息均可丢，Bridge 不依赖其送达保证活性）。
    pub fn send(&mut self, msg: &Msg) {
        let Some(frame) = encode(msg, self.seq) else {
            crate::warn!("ipc: frame too large, dropped {:#06x}", msg.type_code());
            return;
        };
        self.seq = self.seq.wrapping_add(1);
        match self.sock.send(&frame) {
            Ok(_) => {}
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                crate::debug!("ipc: peer busy, dropped {:#06x}", msg.type_code());
            }
            Err(e) => crate::debug!("ipc send: {e}"),
        }
    }
}
