//! Read-only deterministic scoring. Candidate retrieval remains platform-owned.
use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

pub(crate) const MAX_REQUEST_BYTES: usize = 2 * 1024 * 1024;
pub(crate) const MAX_TERMS: usize = 64;
pub(crate) const MAX_TERM_BYTES: usize = 512;
pub(crate) const MAX_CANDIDATES: usize = 128;
pub(crate) const MAX_CANDIDATE_BYTES: usize = 128 * 1024;
const INVALID: &str = "xingshi.semantic_score.request_invalid";
const TOO_BROAD: &str = "xingshi.semantic_score.request_too_broad";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ScoreRequest {
    schema_version: u32,
    terms: Vec<String>,
    candidates: Vec<String>,
}

#[derive(Debug, Serialize)]
pub(crate) struct ScoreResult {
    schema_version: u32,
    scores_micros: Vec<u32>,
}

struct PreparedTerm {
    text: String,
    features: BTreeSet<String>,
}

fn prepare_terms(terms: &[String]) -> Vec<PreparedTerm> {
    terms
        .iter()
        .map(|term| {
            let text = term.to_lowercase();
            let features = text_features(&text);
            PreparedTerm { text, features }
        })
        .collect()
}

fn score_candidate(terms: &[PreparedTerm], candidate: &str) -> u32 {
    let candidate = candidate.to_lowercase();
    let candidate_features = text_features(&candidate);
    if candidate_features.is_empty() {
        return 0;
    }
    let mut best = 0_u32;
    for term in terms {
        if candidate.contains(&term.text) {
            return 1_000_000;
        }
        if term.features.is_empty() {
            continue;
        }
        let intersection = term
            .features
            .iter()
            .filter(|feature| candidate_features.contains(*feature))
            .count() as u64;
        let union = term.features.len() as u64 + candidate_features.len() as u64 - intersection;
        if let Some(score) = intersection.saturating_mul(1_000_000).checked_div(union) {
            let score = u32::try_from(score).unwrap_or(1_000_000);
            best = best.max(score);
        }
    }
    best
}

// Preserve Rust Unicode classification, lowercase and feature ordering exactly.
fn text_features(value: &str) -> std::collections::BTreeSet<String> {
    let mut features = value
        .split(|character: char| !character.is_alphanumeric())
        .filter(|part| !part.is_empty())
        .map(str::to_owned)
        .collect::<std::collections::BTreeSet<_>>();
    let compact = value
        .chars()
        .filter(|character| character.is_alphanumeric())
        .collect::<Vec<_>>();
    for window in compact.windows(2) {
        features.insert(window.iter().collect());
    }
    features
}

pub(crate) fn score_json(bytes: &[u8]) -> Result<ScoreResult, String> {
    if bytes.is_empty() || bytes.len() > MAX_REQUEST_BYTES {
        return Err(TOO_BROAD.to_owned());
    }
    let request: ScoreRequest =
        serde_json::from_slice(bytes).map_err(|_| INVALID.to_owned())?;
    if request.schema_version != 1 || request.terms.is_empty() {
        return Err(INVALID.to_owned());
    }
    if request.terms.len() > MAX_TERMS || request.candidates.len() > MAX_CANDIDATES {
        return Err(TOO_BROAD.to_owned());
    }
    let mut seen = BTreeSet::new();
    for term in &request.terms {
        if term.len() > MAX_TERM_BYTES {
            return Err(TOO_BROAD.to_owned());
        }
        if term.trim().is_empty() || term.trim() != term || !seen.insert(term.to_lowercase()) {
            return Err(INVALID.to_owned());
        }
    }
    if request.candidates.iter().any(|text| text.len() > MAX_CANDIDATE_BYTES) {
        return Err(TOO_BROAD.to_owned());
    }
    let terms = prepare_terms(&request.terms);
    let scores_micros = request
        .candidates
        .iter()
        .map(|candidate| score_candidate(&terms, candidate))
        .collect();
    Ok(ScoreResult { schema_version: 1, scores_micros })
}

#[cfg(test)]
#[path = "semantic_reference.rs"]
mod desktop_reference;

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn score_request(terms: &[&str], candidates: &[&str]) -> Result<ScoreResult, String> {
        score_json(&serde_json::to_vec(&json!({
            "schema_version":1, "terms":terms, "candidates":candidates,
        })).unwrap())
    }

    #[test]
    fn semantic_score_differential_unicode_and_punctuation() {
        let terms = [
            "abc", "AbC", "a b", "星识云图", "手机节能", "https://EXAMPLE.org/a?q=1",
            "_:/%+", "\u{130}", "\u{df}", "\u{3a3}", "\u{212a}",
            "\u{b2}", "\u{2167}", "\u{301}", "\u{1f31f}", "\u{10400}",
        ].map(str::to_owned);
        let candidates = [
            "", " \n\t", "_:/%+", "a", "abcd", "abc abc", "a\nb", "AB C",
            "星识云图和手机节能", "https://example.org/a?q=1&tag=手机", "\u{130}i",
            "SS\u{df}", "\u{3c2}\u{3c3}", "K\u{212a}", "2\u{b2}\u{2167}",
            "i\u{301}", "\u{1f31f}", "\u{10428}", "\0abc",
        ];
        let prepared = prepare_terms(&terms);
        for candidate in candidates {
            assert_eq!(score_candidate(&prepared, candidate), desktop_reference::score(&terms, candidate));
        }
        // Original feature-empty candidates score zero even on an exact punctuation match.
        assert_eq!(score_request(&["_:/%+"], &["_:/%+"]).unwrap().scores_micros, vec![0]);
    }

    #[test]
    fn semantic_score_differential_generated_corpus() {
        let alphabet = [
            'a', 'B', 'c', '1', '2', ' ', '-', '/', '.', '_', '?', '\n',
            '星', '识', '云', '图', '手', '机', '\u{130}', '\u{df}', '\u{3a3}',
            '\u{3c2}', '\u{212a}', '\u{b2}', '\u{2167}', '\u{301}', '\u{1f31f}', '\u{10400}',
        ];
        let mut state = 0x6a09e667f3bcc909_u64;
        let mut next = || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            state
        };
        for _ in 0..2048 {
            let terms: Vec<String> = (0..6).map(|_| {
                let length = (next() % 18) as usize;
                (0..length).map(|_| alphabet[next() as usize % alphabet.len()]).collect()
            }).collect();
            let prepared = prepare_terms(&terms);
            for _ in 0..4 {
                let length = (next() % 120) as usize;
                let candidate: String = (0..length)
                    .map(|_| alphabet[next() as usize % alphabet.len()]).collect();
                assert_eq!(score_candidate(&prepared, &candidate), desktop_reference::score(&terms, &candidate));
            }
        }
    }

    #[test]
    fn semantic_score_contract_rejects_invalid_without_truncation() {
        for terms in [vec![], vec![""], vec![" "], vec!["abc", "ABC"], vec![" abc"], vec!["abc "]] {
            assert_eq!(score_request(&terms, &["abc"]).unwrap_err(), INVALID);
        }
        for value in [
            json!({"schema_version":2,"terms":["abc"],"candidates":[]}),
            json!({"schema_version":1,"terms":[1],"candidates":[]}),
            json!({"schema_version":1,"terms":["abc"],"candidates":[null]}),
            json!({"schema_version":1,"terms":["abc"],"candidates":[],"extra":true}),
        ] {
            assert_eq!(score_json(&serde_json::to_vec(&value).unwrap()).unwrap_err(), INVALID);
        }
        assert_eq!(score_json(b"{").unwrap_err(), INVALID);
        assert_eq!(score_json(&vec![b' '; MAX_REQUEST_BYTES + 1]).unwrap_err(), TOO_BROAD);
        assert_eq!(score_request(&[&"a".repeat(MAX_TERM_BYTES + 1)], &[]).unwrap_err(), TOO_BROAD);
        assert_eq!(score_request(&["abc"], &[&"a".repeat(MAX_CANDIDATE_BYTES + 1)]).unwrap_err(), TOO_BROAD);
        assert_eq!(score_request(&["abc"], &vec!["abc"; MAX_CANDIDATES + 1]).unwrap_err(), TOO_BROAD);
        let too_many: Vec<String> = (0..MAX_TERMS + 1).map(|number| format!("term{number}")).collect();
        let refs: Vec<&str> = too_many.iter().map(String::as_str).collect();
        assert_eq!(score_request(&refs, &[]).unwrap_err(), TOO_BROAD);
    }

    #[test]
    fn semantic_score_order_bounds_and_empty_candidate_set() {
        assert!(score_request(&["abc"], &[]).unwrap().scores_micros.is_empty());
        assert_eq!(score_request(&["abc"], &["abc", "", "abc abc", "___", "def"]).unwrap().scores_micros,
            vec![1_000_000, 0, 1_000_000, 0, 0]);
        let allowed = "a".repeat(MAX_CANDIDATE_BYTES);
        assert_eq!(score_request(&["a"], &[&allowed]).unwrap().scores_micros, vec![1_000_000]);
        let term = "a".repeat(MAX_TERM_BYTES);
        assert_eq!(score_request(&[&term], &[&term]).unwrap().scores_micros, vec![1_000_000]);
    }

    #[test]
    fn semantic_score_c_abi_buffers_and_failure_contract() {
        let input = br#"{"schema_version":1,"terms":["abc"],"candidates":["abc","def"]}"#;
        let mut output = std::ptr::null_mut();
        let mut length = 0;
        let code = unsafe { crate::yichen_xingshi_score_batch(input.as_ptr(), input.len(), &mut output, &mut length) };
        assert_eq!(code, 0);
        let envelope: serde_json::Value = unsafe {
            serde_json::from_slice(std::slice::from_raw_parts(output, length)).unwrap()
        };
        assert_eq!(envelope, json!({"ok":true,"result":{"schema_version":1,"scores_micros":[1_000_000,0]}}));
        unsafe { crate::yichen_identity_free(output, length); }

        output = std::ptr::null_mut();
        length = 0;
        let code = unsafe { crate::yichen_xingshi_score_batch(std::ptr::null(), 0, &mut output, &mut length) };
        assert_eq!(code, 0);
        let envelope: serde_json::Value = unsafe {
            serde_json::from_slice(std::slice::from_raw_parts(output, length)).unwrap()
        };
        assert_eq!(envelope, json!({"ok":false,"error":INVALID}));
        unsafe { crate::yichen_identity_free(output, length); }
        assert_eq!(unsafe { crate::yichen_xingshi_score_batch(input.as_ptr(), input.len(), std::ptr::null_mut(), &mut length) }, 1);
    }
}
