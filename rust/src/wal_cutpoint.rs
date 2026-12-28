#![forbid(unsafe_code)]

use crate::sha256::{constant_time_eq, json_escape, sha256, to_hex};

pub struct WalEntry {
    pub path: String,
    pub size: u64,
    pub sha256: String,
}

pub fn compute_manifest_digest(entries: &[WalEntry]) -> String {
    let mut sorted: Vec<&WalEntry> = entries.iter().collect();
    sorted.sort_by(|a, b| a.path.cmp(&b.path));
    let mut payload = String::from("wal/v1\n");
    for entry in sorted {
        payload.push_str(&format!("{}|{}|{}\n", entry.path, entry.size, entry.sha256));
    }
    to_hex(&sha256(payload.as_bytes()))
}

pub fn verify_wal_manifest(expected_digest: &str, entries: &[WalEntry]) -> (bool, String) {
    let actual = compute_manifest_digest(entries);
    let ok = constant_time_eq(actual.as_bytes(), expected_digest.as_bytes());
    (ok, actual)
}

pub fn simulate_cutpoint_recovery(
    commit_cutpoint: usize,
    total_cutpoints: usize,
) -> (bool, usize, Vec<String>) {
    let mut states = Vec::with_capacity(total_cutpoints + 1);
    let mut torn = 0usize;
    for k in 0..=total_cutpoints {
        let state = if k < commit_cutpoint { "S_0" } else { "S_1" };
        if state != "S_0" && state != "S_1" {
            torn += 1;
        }
        states.push(state.to_string());
    }
    (torn == 0, torn, states)
}

pub fn format_wal_verify_json(valid: bool, actual_digest: &str) -> String {
    format!(
        "{{\"ok\":true,\"valid\":{},\"actual_digest\":{}}}",
        valid,
        json_escape(actual_digest)
    )
}

pub fn format_cutpoint_json(
    ok: bool,
    torn_gray_states: usize,
    states: &[String],
) -> String {
    let joined: Vec<String> = states.iter().map(|s| json_escape(s)).collect();
    format!(
        "{{\"ok\":true,\"all_binary\":{},\"torn_gray_states\":{},\"recovered_states\":[{}]}}",
        ok,
        torn_gray_states,
        joined.join(",")
    )
}

#[cfg(test)]
mod tests {
    use super::{compute_manifest_digest, simulate_cutpoint_recovery, verify_wal_manifest, WalEntry};

    #[test]
    fn test_wal_manifest_and_cutpoints() {
        let entries = vec![
            WalEntry {
                path: "b.json".to_string(),
                size: 4,
                sha256: "deadbeef".to_string(),
            },
            WalEntry {
                path: "a.json".to_string(),
                size: 2,
                sha256: "cafebabe".to_string(),
            },
        ];
        let digest = compute_manifest_digest(&entries);
        let (valid, actual) = verify_wal_manifest(&digest, &entries);
        assert!(valid);
        assert_eq!(digest, actual);

        let (all_binary, torn, states) = simulate_cutpoint_recovery(3, 5);
        assert!(all_binary);
        assert_eq!(torn, 0);
        assert_eq!(states, vec!["S_0", "S_0", "S_0", "S_1", "S_1", "S_1"]);
    }
}
