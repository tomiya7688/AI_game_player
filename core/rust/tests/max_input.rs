//! 最大入力の復号時間とheap使用量を測る報告用の試験です。値は性能保証ではありません。
//! 計数が他の試験と混ざらないよう、試験1件だけの別binaryにしています。

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use ai_game_player_core::protocol::{decode_frame, MAX_BODY_BYTES};

static CURRENT: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);

// {
//   "責務": "確保量と最大値を数えるallocator",
//   "フィールド": {}
// }
struct Counting;

// 安全性: 確保と解放はSystemへそのまま委ね、計数だけを追加する。
unsafe impl GlobalAlloc for Counting {
    // {
    //   "責務": "確保して計数する",
    //   "処理": ["現在量を加算し最大値を更新する", "Systemで確保する"],
    //   "引数": {"layout": "確保する大きさと整列"},
    //   "戻り値": {"pointer": "確保した領域"}
    // }
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let now = CURRENT.fetch_add(layout.size(), Ordering::SeqCst) + layout.size();
        PEAK.fetch_max(now, Ordering::SeqCst);
        System.alloc(layout)
    }

    // {
    //   "責務": "解放して計数する",
    //   "処理": ["現在量を減らす", "Systemで解放する"],
    //   "引数": {"pointer": "解放する領域", "layout": "確保時の指定"},
    //   "戻り値": []
    // }
    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        CURRENT.fetch_sub(layout.size(), Ordering::SeqCst);
        System.dealloc(pointer, layout)
    }
}

#[global_allocator]
static ALLOCATOR: Counting = Counting;

// {
//   "責務": "上限ちょうどの本文を作る",
//   "処理": ["閉じ括弧を残して要素を詰め、空白で65536 byteにする"],
//   "引数": {"item": "番号から要素を作る関数"},
//   "戻り値": {"frame": "headerと65536 byteの本文"}
// }
fn filled(item: impl Fn(usize) -> String) -> Vec<u8> {
    let mut body = String::from("{");
    for index in 0.. {
        let next = item(index);
        if body.len() + next.len() + 2 > MAX_BODY_BYTES {
            break;
        }
        if index > 0 {
            body.push(',');
        }
        body.push_str(&next);
    }
    body.push('}');
    body.push_str(&" ".repeat(MAX_BODY_BYTES - body.len()));
    let mut frame = (body.len() as u32).to_le_bytes().to_vec();
    frame.extend_from_slice(body.as_bytes());
    frame
}

#[test]
fn report_maximum_input_cost() {
    let cases: [(&str, Vec<u8>); 3] = [
        ("many-keys", filled(|i| format!("\"{i:x}\":0"))),
        (
            "nested-arrays",
            filled(|i| format!("\"{i:x}\":[{}]", vec!["[]"; 128].join(","))),
        ),
        (
            "long-strings",
            filled(|i| format!("\"{i:x}\":\"{}\"", "a".repeat(4096))),
        ),
    ];
    for (name, frame) in &cases {
        let base = CURRENT.load(Ordering::SeqCst);
        PEAK.store(base, Ordering::SeqCst);
        let started = Instant::now();
        let result = decode_frame(frame);
        let elapsed = started.elapsed();
        let peak = PEAK.load(Ordering::SeqCst) - base;
        assert!(result.is_err());
        println!(
            "max-input {name}: body={} result={result:?} time={elapsed:?} peak_heap={peak}",
            frame.len() - 4
        );
    }
}
