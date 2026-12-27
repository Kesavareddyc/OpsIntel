"""Replay-local references to existing candidate evidence, never invented DB IDs.

These references resolve to precisely one G3.2 signal or raw association.
G3.4 may translate them to scoped incident_evidence IDs after reconciliation.
"""
from dataclasses import dataclass

from app.domain.correlation.engine import Candidate, RawAssociation, SignalAssociation, scope
from app.domain.telemetry.observations import EventRef
from app.domain.detection.oie import fingerprint


@dataclass(frozen=True)
class EvidenceRef:
    kind: str
    anchor: EventRef
    signal_fingerprint: str | None = None

    def __post_init__(self):
        if (self.kind not in ("signal","raw") or
                (self.kind=="signal") != bool(self.signal_fingerprint)):
            raise ValueError("Evidence reference must identify one signal or raw event.")

    @property
    def order(self):
        return self.anchor.order,self.kind,self.signal_fingerprint or ""


def signal_ref(association):
    s=association.signal
    return EvidenceRef("signal",s.anchor,s.signal_fingerprint)


def raw_ref(association):
    return EvidenceRef("raw",association.raw.ref)


@dataclass(frozen=True)
class HypothesisLink:
    evidence: EvidenceRef
    role: str
    rationale: str

    def __post_init__(self):
        if self.role not in ("supports","conflicts","context") or not self.rationale.strip():
            raise ValueError("Invalid hypothesis evidence role or rationale.")


class CandidateEvidence:
    """Validate scope and exact membership; expose same-candidate lookup only."""
    def __init__(self,candidate: Candidate):
        self.candidate=candidate
        self.members={}
        self.signals={}
        self.raw={}
        bound=(candidate.dataset_id,candidate.service_id)
        for a in candidate.signals:
            ref=signal_ref(a)
            if (scope(ref.anchor)!=bound or ref.anchor.event_id in self.signals or
                    a.relationship not in ("symptom","context") or
                    any(scope(link.ref)!=bound for link in a.signal.evidence)):
                raise ValueError("Invalid scoped candidate signal membership.")
            self.members[ref]=a
            self.signals[ref.anchor.event_id]=a
        for a in candidate.raw_context:
            ref=raw_ref(a)
            if (scope(ref.anchor)!=bound or ref.anchor.event_id in self.raw or
                    a.relationship not in ("context","candidate_change","conflicting") or
                    any(scope(anchor)!=bound for anchor in a.related_anchors)):
                raise ValueError("Invalid scoped candidate raw membership.")
            self.members[ref]=a
            self.raw[ref.anchor.event_id]=a
        for witness in candidate.qualification.witnesses:
            if not witness.signals:
                raise ValueError("Missing qualification witness.")
            for s in witness.signals:
                a=self.signals.get(s.anchor.event_id)
                if a is None or a.signal!=s:
                    raise ValueError("Qualification witness outside candidate evidence.")

    @property
    def identity(self):
        """Evidence-set guard only, not a persisted revision/incident key."""
        return fingerprint({
            "core":self.candidate.core_key,
            "scope":[self.candidate.dataset_id,self.candidate.service_id],
            "family":self.candidate.family,
            "onset":self.candidate.started_at.isoformat(),
            "members":[(ref.kind,ref.anchor.document(),ref.signal_fingerprint,a.relationship,
                        [r.document() for r in a.related_anchors] if isinstance(a,RawAssociation) else a.metric_key)
                       for ref,a in sorted(self.members.items(),key=lambda item:item[0].order)],
            "gates":[(w.gate,[s.signal_fingerprint for s in w.signals]) for w in self.candidate.qualification.witnesses],
            "severity":self.candidate.severity,
        })

    def require(self,ref: EvidenceRef) -> SignalAssociation | RawAssociation:
        if ref not in self.members:
            raise ValueError("Link outside candidate evidence.")
        return self.members[ref]


def unique_links(links):
    """One link per evidence member; conflicting role takes precedence.

    All roles describe the hypothesis relative to the member, not its raw
    incident membership. Retain deterministic rationale for one relationship.
    """
    result={}
    priority={"context":0,"supports":1,"conflicts":2}
    for link in links:
        old=result.get(link.evidence)
        if old is None or priority[link.role]>priority[old.role]:
            result[link.evidence]=link
    return tuple(sorted(result.values(),key=lambda l:({"supports":0,"conflicts":1,"context":2}[l.role],l.evidence.order)))
