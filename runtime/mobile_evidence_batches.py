"""Exact original greedy packing, without serializing every growing prefix."""
from core.beichen_hub.xingshi_graph import formal_analysis as original


class _BatchSize:
    def __init__(self, tier, ordinal):
        self.base = len(original._canonical_json(original._evidence_batch(
            tier=tier, ordinal=ordinal, fragments=[])).encode("utf-8"))
        self.count = self.chars = self.fragment_bytes = 0
        self.records, self.memory, self.evidence = set(), {}, {}

    def add(self, fragment, encoded_size):
        self.count += 1
        self.chars += len(str(fragment["text"]))
        self.fragment_bytes += encoded_size
        self.records.add(str(fragment["record_id"]))
        for name in ("memory", "evidence"):
            refs = getattr(self, name)
            for value in fragment[name + "_refs"]:
                value = str(value)
                if value not in refs:
                    refs[value] = len(original._canonical_json(value).encode("utf-8"))

    def size(self):
        # Empty [] delimiters and the zero scalar digits are in base. Sorting
        # changes order, never encoded length. Separators have no whitespace.
        commas = max(0, self.count - 1)
        size = self.base + self.fragment_bytes + commas
        for refs in (self.memory, self.evidence):
            size += sum(refs.values()) + max(0, len(refs) - 1)
        for value in (self.count, len(self.records), self.chars + commas):
            size += len(str(value)) - 1
        return size


def build_evidence_batches(items, *, tier):
    """Retain original fragments, exact limits, greedy boundaries and errors."""
    fragments = []
    cap = original.MAX_FORMAL_EVIDENCE_BATCH_STORED_BYTES
    for item in items:
        text = original._canonical_json({"section": item["section"], "value": item["value"]})
        chunk_bytes = original.MAX_FORMAL_EVIDENCE_FRAGMENT_BYTES
        while True:
            texts = original._utf8_chunks(text, chunk_bytes)
            start, candidates = 0, []
            for index, chunk in enumerate(texts, 1):
                fragment = {"record_id": str(item["record_id"]), "fragment_index": index,
                    "fragment_count": len(texts), "char_start": start,
                    "char_end_exclusive": start + len(chunk), "utf8_bytes": len(chunk.encode("utf-8")),
                    "text": chunk, "memory_refs": sorted(set(str(ref) for ref in item["memory_refs"])),
                    "evidence_refs": sorted(set(str(ref) for ref in item["evidence_refs"]))}
                start += len(chunk)
                candidates.append((fragment, len(original._canonical_json(fragment).encode("utf-8"))))
            fits = True
            for fragment, size in candidates:
                single = _BatchSize(tier, 1)
                single.add(fragment, size)
                if single.size() > cap:
                    fits = False
                    break
            if fits:
                fragments.extend(candidates)
                break
            chunk_bytes //= 2
            if chunk_bytes < 256:
                raise ValueError("xingshi.formal.evidence_item_unbatchable")
    batches, current = [], []
    meter = _BatchSize(tier, 1)
    for fragment, size in fragments:
        meter.add(fragment, size)
        if current and meter.size() > cap:
            batches.append(original._evidence_batch(tier=tier, ordinal=len(batches) + 1, fragments=current))
            current = []
            meter = _BatchSize(tier, len(batches) + 1)
            meter.add(fragment, size)
        current.append(fragment)
    if current:
        batches.append(original._evidence_batch(tier=tier, ordinal=len(batches) + 1, fragments=current))
    # Final serialization is authoritative, not just the incremental counter.
    if any(original._stored_evidence_batch_bytes(batch) > cap for batch in batches):
        raise ValueError("xingshi.formal.evidence_batch_too_large")
    return batches
