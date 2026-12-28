#![forbid(unsafe_code)]

use crate::sha256::{json_escape, sha256, to_hex};

pub struct BisectOutcome {
    pub diverged: bool,
    pub event_index: Option<usize>,
    pub byte_offset: Option<usize>,
    pub probes: usize,
    pub reason: String,
    pub root_a: String,
    pub root_b: String,
    pub window_a_hex: String,
    pub window_b_hex: String,
    pub frame_a_sha256: String,
    pub frame_b_sha256: String,
}

pub fn build_merkle_tape(frames: &[Vec<u8>]) -> Vec<[u8; 32]> {
    let mut hashes = Vec::with_capacity(frames.len());
    let mut prev = [0u8; 32];
    for frame in frames {
        let len_be = (frame.len() as u64).to_be_bytes();
        let mut buf = Vec::with_capacity(32 + 8 + 1 + frame.len());
        buf.extend_from_slice(&prev);
        buf.extend_from_slice(&len_be);
        buf.push(b'|');
        buf.extend_from_slice(frame);
        let h = sha256(&buf);
        hashes.push(h);
        prev = h;
    }
    hashes
}

pub fn first_byte_diff(a: &[u8], b: &[u8]) -> usize {
    let min_len = a.len().min(b.len());
    for i in 0..min_len {
        if a[i] != b[i] {
            return i;
        }
    }
    min_len
}

fn context_window_hex(data: &[u8], offset: usize) -> String {
    let start = offset.saturating_sub(16);
    let end = (start + 64).min(data.len());
    to_hex(&data[start..end])
}

pub fn bisect_prefix_hashes(frames_a: &[Vec<u8>], frames_b: &[Vec<u8>]) -> BisectOutcome {
    let hashes_a = build_merkle_tape(frames_a);
    let hashes_b = build_merkle_tape(frames_b);
    let root_a = hashes_a
        .last()
        .map(|h| to_hex(h))
        .unwrap_or_else(|| to_hex(&[0u8; 32]));
    let root_b = hashes_b
        .last()
        .map(|h| to_hex(h))
        .unwrap_or_else(|| to_hex(&[0u8; 32]));

    if hashes_a.len() == hashes_b.len() && root_a == root_b {
        return BisectOutcome {
            diverged: false,
            event_index: None,
            byte_offset: None,
            probes: 0,
            reason: "MATCH".to_string(),
            root_a,
            root_b,
            window_a_hex: String::new(),
            window_b_hex: String::new(),
            frame_a_sha256: String::new(),
            frame_b_sha256: String::new(),
        };
    }

    let min_len = hashes_a.len().min(hashes_b.len());
    let (mut lo, mut hi, mut probes) = (0usize, min_len, 0usize);
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        probes += 1;
        if hashes_a[mid] == hashes_b[mid] {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }

    if lo == min_len {
        let reason = if frames_a.len() < frames_b.len() {
            "EOF"
        } else {
            "EXTRA_EVENT"
        };
        return BisectOutcome {
            diverged: true,
            event_index: Some(min_len),
            byte_offset: Some(0),
            probes,
            reason: reason.to_string(),
            root_a,
            root_b,
            window_a_hex: String::new(),
            window_b_hex: String::new(),
            frame_a_sha256: String::new(),
            frame_b_sha256: String::new(),
        };
    }

    let b_off = first_byte_diff(&frames_a[lo], &frames_b[lo]);
    BisectOutcome {
        diverged: true,
        event_index: Some(lo),
        byte_offset: Some(b_off),
        probes,
        reason: "BYTE_DIFF".to_string(),
        root_a,
        root_b,
        window_a_hex: context_window_hex(&frames_a[lo], b_off),
        window_b_hex: context_window_hex(&frames_b[lo], b_off),
        frame_a_sha256: to_hex(&sha256(&frames_a[lo])),
        frame_b_sha256: to_hex(&sha256(&frames_b[lo])),
    }
}

pub fn format_bisect_json(out: &BisectOutcome) -> String {
    let idx = out
        .event_index
        .map(|v| v.to_string())
        .unwrap_or_else(|| "null".to_string());
    let off = out
        .byte_offset
        .map(|v| v.to_string())
        .unwrap_or_else(|| "null".to_string());
    format!(
        "{{\"ok\":true,\"diverged\":{},\"event_index\":{},\"byte_offset\":{},\"probes\":{},\"reason\":{},\"root_a\":{},\"root_b\":{},\"window_a_hex\":{},\"window_b_hex\":{},\"frame_a_sha256\":{},\"frame_b_sha256\":{}}}",
        out.diverged,
        idx,
        off,
        out.probes,
        json_escape(&out.reason),
        json_escape(&out.root_a),
        json_escape(&out.root_b),
        json_escape(&out.window_a_hex),
        json_escape(&out.window_b_hex),
        json_escape(&out.frame_a_sha256),
        json_escape(&out.frame_b_sha256),
    )
}

#[cfg(test)]
mod tests {
    use super::{bisect_prefix_hashes, build_merkle_tape, first_byte_diff};

    #[test]
    fn test_length_delimited_merkle_blocks_concat_collision() {
        let a = vec![b"ab".to_vec(), b"c".to_vec()];
        let b = vec![b"a".to_vec(), b"bc".to_vec()];
        let ha = build_merkle_tape(&a);
        let hb = build_merkle_tape(&b);
        assert_ne!(ha[0], hb[0]);
        assert_ne!(ha[1], hb[1]);
    }

    #[test]
    fn test_bisect_exact_and_uneven() {
        let a = vec![b"e0".to_vec(), b"e1-ok".to_vec(), b"e2-X".to_vec()];
        let b = vec![b"e0".to_vec(), b"e1-ok".to_vec(), b"e2-Y".to_vec()];
        let out = bisect_prefix_hashes(&a, &b);
        assert!(out.diverged);
        assert_eq!(out.event_index, Some(2));
        assert_eq!(out.byte_offset, Some(3));
        assert_eq!(first_byte_diff(b"abc", b"abd"), 2);

        let short = vec![b"e0".to_vec()];
        let long = vec![b"e0".to_vec(), b"e1".to_vec()];
        let uneven = bisect_prefix_hashes(&short, &long);
        assert!(uneven.diverged);
        assert_eq!(uneven.event_index, Some(1));
        assert_eq!(uneven.byte_offset, Some(0));
        assert_eq!(uneven.reason, "EOF");
    }
}
