#![forbid(unsafe_code)]

mod merkle_bisect;
mod sha256;
mod wal_cutpoint;

use std::io::Read;

use merkle_bisect::{bisect_prefix_hashes, build_merkle_tape, format_bisect_json};
use sha256::{from_hex, json_escape, to_hex};
use wal_cutpoint::{
    format_cutpoint_json, format_wal_verify_json, simulate_cutpoint_recovery, verify_wal_manifest,
    WalEntry,
};

const MAX_STDIN_BYTES: usize = 4 * 1024 * 1024;

fn read_bounded_stdin() -> Result<String, String> {
    let mut buf = Vec::new();
    let stdin = std::io::stdin();
    let mut handle = stdin.take((MAX_STDIN_BYTES + 1) as u64);
    handle
        .read_to_end(&mut buf)
        .map_err(|e| format!("stdin read error: {e}"))?;
    if buf.len() > MAX_STDIN_BYTES {
        return Err("payload exceeds 4 MiB guard".to_string());
    }
    String::from_utf8(buf).map_err(|e| format!("invalid utf-8: {e}"))
}

fn extract_string_field(input: &str, key: &str) -> Option<String> {
    let pattern = format!("\"{key}\"");
    let idx = input.find(&pattern)?;
    let rest = &input[idx + pattern.len()..];
    let colon = rest.find(':')?;
    let after_colon = rest[colon + 1..].trim_start();
    if !after_colon.starts_with('"') {
        return None;
    }
    parse_json_string(&after_colon[1..])
}

fn parse_json_string(s: &str) -> Option<String> {
    let mut out = String::new();
    let mut chars = s.chars();
    while let Some(ch) = chars.next() {
        match ch {
            '"' => return Some(out),
            '\\' => match chars.next()? {
                '"' => out.push('"'),
                '\\' => out.push('\\'),
                'n' => out.push('\n'),
                'r' => out.push('\r'),
                't' => out.push('\t'),
                other => out.push(other),
            },
            other => out.push(other),
        }
    }
    None
}

fn extract_usize_field(input: &str, key: &str) -> Option<usize> {
    let pattern = format!("\"{key}\"");
    let idx = input.find(&pattern)?;
    let rest = &input[idx + pattern.len()..];
    let colon = rest.find(':')?;
    let after = rest[colon + 1..].trim_start();
    let digits: String = after.chars().take_while(|c| c.is_ascii_digit()).collect();
    digits.parse::<usize>().ok()
}

fn extract_string_array(input: &str, key: &str) -> Vec<String> {
    let pattern = format!("\"{key}\"");
    let Some(idx) = input.find(&pattern) else {
        return Vec::new();
    };
    let rest = &input[idx + pattern.len()..];
    let Some(open) = rest.find('[') else {
        return Vec::new();
    };
    let mut items = Vec::new();
    let mut slice = &rest[open + 1..];
    loop {
        let trimmed = slice.trim_start();
        if trimmed.is_empty() || trimmed.starts_with(']') {
            break;
        }
        if let Some(after_comma) = trimmed.strip_prefix(',') {
            slice = after_comma;
            continue;
        }
        if let Some(after_quote) = trimmed.strip_prefix('"') {
            if let Some(end_q) = after_quote.find('"') {
                items.push(after_quote[..end_q].to_string());
                slice = &after_quote[end_q + 1..];
                continue;
            }
        }
        break;
    }
    items
}

fn decode_hex_frames(hex_items: &[String]) -> Result<Vec<Vec<u8>>, String> {
    let mut frames = Vec::with_capacity(hex_items.len());
    for h in hex_items {
        frames.push(from_hex(h)?);
    }
    Ok(frames)
}

fn parse_wal_entries(input: &str) -> Vec<WalEntry> {
    let paths = extract_string_array(input, "paths");
    let sha256s = extract_string_array(input, "sha256s");
    let sizes = extract_string_array(input, "sizes");
    let count = paths.len().min(sha256s.len()).min(sizes.len());
    let mut entries = Vec::with_capacity(count);
    for i in 0..count {
        let size = sizes[i].parse::<u64>().unwrap_or(0);
        entries.push(WalEntry {
            path: paths[i].clone(),
            size,
            sha256: sha256s[i].clone(),
        });
    }
    entries
}

fn dispatch(input: &str) -> Result<String, String> {
    let cmd = extract_string_field(input, "cmd").ok_or("missing cmd")?;
    match cmd.as_str() {
        "ping" => Ok(
            "{\"ok\":true,\"worker\":\"hermetic-atom-worker\",\"version\":\"0.1.0\"}".to_string(),
        ),
        "build_merkle_tape" => {
            let frames = decode_hex_frames(&extract_string_array(input, "frames_hex"))?;
            let hashes = build_merkle_tape(&frames);
            let hex_hashes: Vec<String> = hashes
                .iter()
                .map(|h| json_escape(&to_hex(h)))
                .collect();
            let root = hashes
                .last()
                .map(|h| to_hex(h))
                .unwrap_or_else(|| to_hex(&[0u8; 32]));
            Ok(format!(
                "{{\"ok\":true,\"hashes\":[{}],\"root\":{}}}",
                hex_hashes.join(","),
                json_escape(&root)
            ))
        }
        "bisect_prefix_hashes" => {
            let fa = decode_hex_frames(&extract_string_array(input, "frames_a_hex"))?;
            let fb = decode_hex_frames(&extract_string_array(input, "frames_b_hex"))?;
            Ok(format_bisect_json(&bisect_prefix_hashes(&fa, &fb)))
        }
        "verify_wal_manifest" => {
            let expected = extract_string_field(input, "manifest_sha256")
                .ok_or("missing manifest_sha256")?;
            let entries = parse_wal_entries(input);
            let (valid, actual) = verify_wal_manifest(&expected, &entries);
            Ok(format_wal_verify_json(valid, &actual))
        }
        "simulate_cutpoint_recovery" => {
            let commit_k = extract_usize_field(input, "commit_cutpoint").unwrap_or(1);
            let total_k = extract_usize_field(input, "total_cutpoints").unwrap_or(4);
            let (ok, torn, states) = simulate_cutpoint_recovery(commit_k, total_k);
            Ok(format_cutpoint_json(ok, torn, &states))
        }
        _ => Err(format!("unknown cmd: {cmd}")),
    }
}

fn main() {
    let result = read_bounded_stdin().and_then(|input| dispatch(&input));
    match result {
        Ok(json_out) => println!("{json_out}"),
        Err(err) => {
            println!("{{\"ok\":false,\"error\":{}}}", json_escape(&err));
            std::process::exit(1);
        }
    }
}
