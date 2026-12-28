"""Bounded shared contract for read-only source findings."""

MAX_READONLY_EVIDENCE_CHARS = 1600
MAX_READONLY_FINDINGS = 4
MAX_READONLY_CITATIONS = 8
MAX_READONLY_MEMORY_CHARS = 1800


def readonly_evidence_lines(summary):

    if (
        type(summary) is not str
        or len(summary)>MAX_READONLY_EVIDENCE_CHARS
    ):
        return None

    lines = [
        line.strip()
        for line in summary.splitlines()
        if line.strip()
    ]

    findings = [
        line for line in lines
        if line.startswith("FINDING: ")
    ]

    evidence = [
        line for line in lines
        if line.startswith("EVIDENCE ")
    ]

    if (
        not 1<=len(findings)<=MAX_READONLY_FINDINGS
        or not 1<=len(evidence)<=MAX_READONLY_CITATIONS
        or len(findings)+len(evidence)!=len(lines)
        or any(
            len(line[9:].strip())<5
            for line in findings
        )
    ):
        return None

    return lines
