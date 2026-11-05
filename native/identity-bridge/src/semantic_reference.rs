// Test oracle copied unchanged from desktop xingshi_formal.rs:13666-13713.
fn deterministic_semantic_score(terms: &[String], candidate: &str) -> u32 {
    let candidate = candidate.to_lowercase();
    let candidate_features = text_features(&candidate);
    if candidate_features.is_empty() {
        return 0;
    }
    let mut best = 0_u32;
    for term in terms {
        let term = term.to_lowercase();
        if candidate.contains(&term) {
            best = best.max(1_000_000);
            continue;
        }
        let term_features = text_features(&term);
        if term_features.is_empty() {
            continue;
        }
        let intersection = term_features
            .iter()
            .filter(|feature| candidate_features.contains(*feature))
            .count() as u64;
        let union = term_features.len() as u64 + candidate_features.len() as u64 - intersection;
        if let Some(score) = intersection.saturating_mul(1_000_000).checked_div(union) {
            let score = u32::try_from(score).unwrap_or(1_000_000);
            best = best.max(score);
        }
    }
    best
}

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

pub(super) fn score(terms: &[String], candidate: &str) -> u32 {
    deterministic_semantic_score(terms, candidate)
}
