//! Golden vectors：`tests/golden/<name>.bin` 是双端（Rust / Python）共同的线格式真值。
//! 线格式有意变更时用 `UPDATE_GOLDEN=1 cargo test -p auri-panel-proto` 重新生成，
//! 并同步 `ibus/tests/test_panel_protocol.py`。

use std::path::PathBuf;

use auri_panel_proto::*;

fn cases() -> Vec<(&'static str, Msg, u32)> {
    vec![
        (
            "hello",
            Msg::Hello {
                proto_version: 1,
                bridge_pid: 4242,
            },
            1,
        ),
        (
            "set_style",
            Msg::SetStyle(Style {
                families: vec!["Noto Sans CJK SC".into(), "思源黑体".into()],
                fallback: vec!["Droid Sans Fallback".into()],
                size: 20.0,
                weight: 700,
                italic: true,
                line_height: 1.5,
                letter_spacing: 0.5,
                color: Some(0x1122_33FF),
                scale_with_system: false,
                orientation: Orientation::Vertical,
            }),
            2,
        ),
        ("set_style_default", Msg::SetStyle(Style::default()), 3),
        (
            "set_anchor",
            Msg::SetAnchor(Anchor {
                epoch: 7,
                rect: Rect {
                    x: -1920,
                    y: 232,
                    w: 2,
                    h: 18,
                },
                scale: 1.25,
                coord_space: CoordSpace::X11Root,
                quality: AnchorQuality::Caret,
            }),
            4,
        ),
        (
            "set_anchor_window",
            Msg::SetAnchor(Anchor {
                epoch: 8,
                rect: Rect {
                    x: 1968,
                    y: 304,
                    w: 0,
                    h: 18,
                },
                scale: 1.0,
                coord_space: CoordSpace::Logical,
                quality: AnchorQuality::Window,
            }),
            10,
        ),
        (
            "show",
            Msg::Show(Show {
                frame_id: 0x0102_0304_0506_0708,
                epoch: 7,
                highlight: 1,
                page: 2,
                page_count: 5,
                candidates: vec![
                    Candidate {
                        label: "1".into(),
                        text: "江苏省".into(),
                        reading: "jiāng sū shěng".into(),
                        badge: Badge::None,
                    },
                    Candidate {
                        label: "2".into(),
                        text: "将".into(),
                        reading: String::new(),
                        badge: Badge::Cloud,
                    },
                ],
                aux: Some("jiang'su'sheng".into()),
                preedit: Some(Preedit {
                    text: "jiangsusheng".into(),
                    cursor: 5,
                    dim_from: None,
                spans: vec![],
                hint: None,
                }),
                aux_badge: Badge::Cloud,
                edge: 0,
                suggestions: Default::default(),
            }),
            5,
        ),
        (
            "show_minimal",
            Msg::Show(Show {
                frame_id: 1,
                epoch: 1,
                highlight: -1,
                page: 0,
                page_count: 0,
                candidates: vec![],
                aux: None,
                preedit: None,
                aux_badge: Badge::None,
                edge: 0,
                suggestions: Default::default(),
            }),
            6,
        ),
        (
            "show_with_spans",
            Msg::Show(Show {
                frame_id: 42,
                epoch: 3,
                highlight: 0,
                page: 0,
                page_count: 1,
                candidates: vec![Candidate {
                    label: "1".into(),
                    text: "你好".into(),
                    reading: String::new(),
                    badge: Badge::None,
                }],
                aux: None,
                preedit: Some(Preedit {
                    text: "你好ni".into(),
                    cursor: 4,
                    dim_from: Some(2),
                    spans: vec![
                        PreeditSpan {
                            start: 0,
                            end: "你好".len() as u32,
                            style: SPAN_STYLE_UNDERLINE_SOLID,
                        },
                        PreeditSpan {
                            start: "你好".len() as u32,
                            end: "你好ni".len() as u32,
                            style: SPAN_STYLE_UNDERLINE_DOTTED,
                        },
                        PreeditSpan {
                            start: "你好".len() as u32,
                            end: "你好ni".len() as u32,
                            style: SPAN_STYLE_DIM,
                        },
                    ],
                hint: None,
                }),
                aux_badge: Badge::None,
                edge: 0,
                suggestions: Default::default(),
            }),
            11,
        ),
        (
            "show_with_hint",
            Msg::Show(Show {
                frame_id: 43,
                epoch: 4,
                highlight: 0,
                page: 0,
                page_count: 1,
                candidates: vec![Candidate {
                    label: "1".into(),
                    text: "上海".into(),
                    reading: String::new(),
                    badge: Badge::None,
                }],
                aux: None,
                preedit: Some(Preedit {
                    text: "shgnhai".into(),
                    cursor: 7,
                    dim_from: None,
                    spans: vec![],
                    hint: Some(" -> Shànghǎi".into()),
                }),
                aux_badge: Badge::None,
                edge: 0,
                suggestions: Default::default(),
            }),
            12,
        ),
        ("hide", Msg::Hide { epoch: 7 }, 7),
        (
            "show_symbol_pad",
            Msg::ShowSymbolPad(SymbolPadShow {
                session_id: 11,
                frame_id: 22,
                active_category: SymbolCategoryId::Math,
                categories: vec![
                    SymbolCategoryTab {
                        id: SymbolCategoryId::Emoji,
                        label: "表情".into(),
                    },
                    SymbolCategoryTab {
                        id: SymbolCategoryId::Math,
                        label: "数学".into(),
                    },
                ],
                recent: vec!["π".into(), "😀".into()],
                page_items: vec!["≤".into(), "≥".into(), "α".into()],
                page: 0,
                page_count: 2,
                groups: vec![
                    SymbolGroupTab {
                        icon: "😀".into(),
                        label: "笑脸".into(),
                        page: 0,
                    },
                    SymbolGroupTab {
                        icon: "🐶".into(),
                        label: "动物".into(),
                        page: 1,
                    },
                ],
                focus_index: 0,
            }),
            20,
        ),
        ("hide_symbol_pad", Msg::HideSymbolPad { session_id: 11 }, 21),
        (
            "user_select_symbol",
            Msg::UserSelectSymbol {
                session_id: 11,
                frame_id: 22,
                section: SymbolSection::Grid,
                index: 1,
            },
            22,
        ),
        (
            "user_symbol_nav",
            Msg::UserSymbolNav {
                session_id: 11,
                frame_id: 22,
                action: SymbolNavAction::SelectCategory {
                    category_id: SymbolCategoryId::Greek,
                },
            },
            23,
        ),
        ("heartbeat", Msg::Heartbeat, 8),
        ("shutdown", Msg::Shutdown, 9),
        (
            "hello_ack",
            Msg::HelloAck {
                proto_version: 1,
                renderer: RendererKind::Cairo,
                surface: SurfaceKind::X11,
            },
            1,
        ),
        (
            "ack",
            Msg::Ack {
                frame_id: 99,
                w: 412,
                h: 38,
            },
            2,
        ),
        (
            "user_select",
            Msg::UserSelect {
                frame_id: 99,
                page_index: 3,
            },
            3,
        ),
        (
            "user_page",
            Msg::UserPage {
                frame_id: 99,
                dir: -1,
            },
            4,
        ),
        (
            "user_action",
            Msg::UserAction {
                frame_id: 99,
                action: PanelAction::OpenPreferences,
            },
            7,
        ),
        (
            "user_select_suggestion",
            Msg::UserSelectSuggestion {
                frame_id: 99,
                slot_index: 2,
            },
            8,
        ),
        ("pong", Msg::Pong, 5),
        (
            "log",
            Msg::Log {
                level: LogLevel::Warn,
                code: LogCode::ScaleLimitation,
                detail: "HDMI-1 scale 2".into(),
            },
            6,
        ),
        (
            "show_with_suggestions",
            Msg::Show(Show {
                frame_id: 50,
                epoch: 5,
                highlight: 0,
                page: 0,
                page_count: 1,
                candidates: vec![Candidate {
                    label: "1".into(),
                    text: "你好".into(),
                    reading: String::new(),
                    badge: Badge::None,
                }],
                aux: Some("您好".into()),
                preedit: Some(Preedit {
                    text: "nihao".into(),
                    cursor: 5,
                    dim_from: None,
                    spans: vec![],
                    hint: None,
                }),
                aux_badge: Badge::Neural,
                edge: 0,
                suggestions: [
                    Some("您好".into()),
                    None,
                    Some("你好呀".into()),
                    None,
                    None,
                ],
            }),
            13,
        ),
    ]
}

fn golden_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/golden")
}

#[test]
fn golden_vectors_round_trip() {
    let dir = golden_dir();
    let update = std::env::var_os("UPDATE_GOLDEN").is_some();
    if update {
        std::fs::create_dir_all(&dir).unwrap();
    }
    for (name, msg, seq) in cases() {
        let bytes = encode(&msg, seq).expect("fits");
        let path = dir.join(format!("{name}.bin"));
        if update {
            std::fs::write(&path, &bytes).unwrap();
        }
        let golden = std::fs::read(&path).unwrap_or_else(|e| panic!("{name}: {e}"));
        assert_eq!(bytes, golden, "{name}: encode differs from golden");
        let (header, decoded) = decode(&golden).unwrap_or_else(|e| panic!("{name}: {e}"));
        assert_eq!(decoded, msg, "{name}: decode differs");
        assert_eq!(header.seq, seq);
        assert_eq!(header.type_code, msg.type_code());
    }
}

#[test]
fn rejects_bad_magic_version_and_length() {
    let good = encode(&Msg::Hide { epoch: 1 }, 0).unwrap();

    let mut bad = good.clone();
    bad[0] ^= 0xFF;
    assert!(matches!(decode(&bad), Err(DecodeError::Magic(_))));

    let mut bad = good.clone();
    bad[4] = 2;
    assert_eq!(decode(&bad), Err(DecodeError::Version(2)));

    let mut bad = good.clone();
    bad.push(0);
    assert!(matches!(decode(&bad), Err(DecodeError::Length { .. })));

    assert_eq!(decode(&good[..10]), Err(DecodeError::Short));
}

#[test]
fn rejects_unknown_type_and_bad_values() {
    let mut frame = encode(&Msg::Heartbeat, 0).unwrap();
    frame[6..8].copy_from_slice(&0x7777u16.to_le_bytes());
    assert_eq!(decode(&frame), Err(DecodeError::UnknownType(0x7777)));

    let mut frame = encode(
        &Msg::SetAnchor(Anchor {
            epoch: 1,
            rect: Rect::default(),
            scale: 1.0,
            coord_space: CoordSpace::Logical,
            quality: AnchorQuality::Composition,
        }),
        0,
    )
    .unwrap();
    let n = frame.len();
    frame[n - 2] = 9;
    assert_eq!(decode(&frame), Err(DecodeError::BadValue("coord_space")));
}

#[test]
fn rejects_invalid_utf8_and_truncated_strings() {
    let mut frame = encode(
        &Msg::Log {
            level: LogLevel::Info,
            code: LogCode::Font,
            detail: "ab".into(),
        },
        0,
    )
    .unwrap();
    let n = frame.len();
    frame[n - 1] = 0xFF;
    assert_eq!(decode(&frame), Err(DecodeError::Utf8));

    let mut frame = encode(
        &Msg::Log {
            level: LogLevel::Info,
            code: LogCode::Font,
            detail: "ab".into(),
        },
        0,
    )
    .unwrap();
    let n = frame.len();
    frame[n - 6..n - 2].copy_from_slice(&100u32.to_le_bytes());
    assert_eq!(decode(&frame), Err(DecodeError::Short));
}

#[test]
fn show_without_aux_badge_byte_decodes_as_none() {
    let msg = Msg::Show(Show {
        frame_id: 1,
        epoch: 1,
        highlight: 0,
        page: 0,
        page_count: 1,
        candidates: vec![],
        aux: Some("您好".into()),
        preedit: None,
        aux_badge: Badge::Neural,
        edge: 0,
        suggestions: Default::default(),
    });
    let mut frame = encode(&msg, 1).unwrap();
    frame.pop();
    frame.pop();
    let len = (frame.len() - HEADER_LEN) as u32;
    frame[8..12].copy_from_slice(&len.to_le_bytes());
    match decode(&frame).unwrap().1 {
        Msg::Show(s) => {
            assert_eq!(s.aux.as_deref(), Some("您好"));
            assert_eq!(s.aux_badge, Badge::None);
            assert_eq!(s.edge, 0);
        }
        other => panic!("unexpected {other:?}"),
    }
}

#[test]
fn show_without_edge_byte_stays_at_rest() {
    let msg = Msg::Show(Show {
        frame_id: 1,
        epoch: 1,
        highlight: 0,
        page: 0,
        page_count: 1,
        candidates: vec![],
        aux: Some("您好".into()),
        preedit: None,
        aux_badge: Badge::Neural,
        edge: -1,
        suggestions: Default::default(),
    });
    let mut frame = encode(&msg, 1).unwrap();
    frame.pop();
    let len = (frame.len() - HEADER_LEN) as u32;
    frame[8..12].copy_from_slice(&len.to_le_bytes());
    match decode(&frame).unwrap().1 {
        Msg::Show(s) => {
            assert_eq!(s.aux_badge, Badge::Neural);
            assert_eq!(s.edge, 0);
        }
        other => panic!("unexpected {other:?}"),
    }
}

#[test]
fn show_edge_round_trips_and_unknown_values_rest() {
    let msg = Msg::Show(Show {
        frame_id: 4,
        epoch: 2,
        highlight: 0,
        page: 1,
        page_count: 3,
        candidates: vec![],
        aux: None,
        preedit: None,
        aux_badge: Badge::None,
        edge: -2,
        suggestions: Default::default(),
    });
    match decode(&encode(&msg, 1).unwrap()).unwrap().1 {
        Msg::Show(s) => assert_eq!(s.edge, -2),
        other => panic!("unexpected {other:?}"),
    }
    let mut frame = encode(&msg, 1).unwrap();
    let n = frame.len();
    frame[n - 1] = 9;
    match decode(&frame).unwrap().1 {
        Msg::Show(s) => assert_eq!(s.edge, 0),
        other => panic!("unexpected {other:?}"),
    }
}

#[test]
fn trailing_bytes_are_ignored_for_forward_compat() {
    let mut frame = encode(&Msg::Hide { epoch: 3 }, 0).unwrap();
    frame.extend_from_slice(&[1, 2, 3]);
    let len = (frame.len() - HEADER_LEN) as u32;
    frame[8..12].copy_from_slice(&len.to_le_bytes());
    assert_eq!(decode(&frame).unwrap().1, Msg::Hide { epoch: 3 });
}

#[test]
fn oversized_frames_are_refused_both_ways() {
    let big = Candidate {
        label: "1".into(),
        text: "字".repeat(30_000),
        reading: String::new(),
        badge: Badge::None,
    };
    let msg = Msg::Show(Show {
        frame_id: 1,
        epoch: 1,
        highlight: 0,
        page: 0,
        page_count: 1,
        candidates: vec![big],
        aux: None,
        preedit: None,
        aux_badge: Badge::None,
        edge: 0,
        suggestions: Default::default(),
    });
    assert!(encode(&msg, 0).is_none());
    assert_eq!(
        decode(&vec![0u8; MAX_FRAME + 1]),
        Err(DecodeError::TooLarge(MAX_FRAME + 1))
    );
}

#[test]
fn show_suggestions_round_trip_and_old_frames_decode_empty() {
    let msg = Msg::Show(Show {
        frame_id: 9,
        epoch: 1,
        highlight: -1,
        page: 0,
        page_count: 0,
        candidates: vec![],
        aux: Some("甲".into()),
        preedit: None,
        aux_badge: Badge::Cloud,
        edge: 0,
        suggestions: [
            Some("甲".into()),
            None,
            Some("乙".into()),
            None,
            Some("丙".into()),
        ],
    });
    let frame = encode(&msg, 1).unwrap();
    match decode(&frame).unwrap().1 {
        Msg::Show(s) => {
            assert_eq!(s.suggestions[0].as_deref(), Some("甲"));
            assert!(s.suggestions[1].is_none());
            assert_eq!(s.suggestions[2].as_deref(), Some("乙"));
            assert_eq!(s.suggestions[4].as_deref(), Some("丙"));
            assert_eq!(s.first_filled_suggestion(), Some("甲"));
        }
        other => panic!("unexpected {other:?}"),
    }
    // 截掉 suggestions 尾部：旧帧仍可解码，槽位全空。
    let bare = Msg::Show(Show {
        frame_id: 9,
        epoch: 1,
        highlight: -1,
        page: 0,
        page_count: 0,
        candidates: vec![],
        aux: Some("甲".into()),
        preedit: None,
        aux_badge: Badge::Cloud,
        edge: 0,
        suggestions: Default::default(),
    });
    let old = encode(&bare, 1).unwrap();
    // bare 不写 suggestions 尾；再确认带 suggestions 的帧去掉尾部后仍可读。
    let mut truncated = frame.clone();
    truncated.truncate(old.len());
    let len = (truncated.len() - HEADER_LEN) as u32;
    truncated[8..12].copy_from_slice(&len.to_le_bytes());
    match decode(&truncated).unwrap().1 {
        Msg::Show(s) => {
            assert!(s.suggestions.iter().all(|x| x.is_none()));
            assert_eq!(s.aux.as_deref(), Some("甲"));
        }
        other => panic!("unexpected {other:?}"),
    }
}

#[test]
fn style_clamps_to_protocol_ranges() {
    let s = Style {
        size: 200.0,
        weight: 50,
        line_height: 0.2,
        letter_spacing: f32::NAN,
        ..Style::default()
    }
    .clamped();
    assert_eq!(s.size, SIZE_MAX);
    assert_eq!(s.weight, WEIGHT_MIN);
    assert_eq!(s.line_height, LINE_HEIGHT_MIN);
    assert_eq!(s.letter_spacing, 0.0);
}

#[test]
fn symbol_nav_close_roundtrip() {
    let msg = Msg::UserSymbolNav {
        session_id: 11,
        frame_id: 22,
        action: SymbolNavAction::Close,
    };
    let bytes = encode(&msg, 30).unwrap();
    let (header, got) = decode(&bytes).unwrap();
    assert_eq!(header.seq, 30);
    assert_eq!(got, msg);
}
