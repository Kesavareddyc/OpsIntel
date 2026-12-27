"""G3.3 read-only composition: snapshot -> candidates -> explanation/actions.

No persistence, stable incident identity, analysis run, workflow mutation,
or operator action execution. G3.4 owns reconciliation and publication.
"""
from dataclasses import dataclass

from app.application.correlation import correlate_snapshot
from app.application.detector_inputs import read_inputs
from app.domain.correlation.engine import Candidate, CorrelationResult
from app.domain.hypotheses.engine import HypothesisAnalysis, evaluate_hypotheses
from app.domain.recommendations.engine import PRIMARY_ACTIONS, Recommendation, recommend


@dataclass(frozen=True)
class Investigation:
    candidate: Candidate
    analysis: HypothesisAnalysis
    recommendations: tuple[Recommendation,...]

    @property
    def primary_actions(self):
        return self.recommendations[:PRIMARY_ACTIONS]


@dataclass(frozen=True)
class InvestigationPreview:
    dataset_id: int
    input_revision: int
    correlation: CorrelationResult
    investigations: tuple[Investigation,...]


def investigate_snapshot(snapshot,*,detected_at):
    correlation=correlate_snapshot(snapshot,detected_at=detected_at)
    logs={log.ref.event_id:log for log in snapshot.logs}
    investigations=[]
    for candidate in correlation.qualified:
        analysis=evaluate_hypotheses(candidate,logs)
        investigations.append(Investigation(candidate,analysis,recommend(candidate,analysis)))
    return InvestigationPreview(snapshot.dataset_id,snapshot.input_revision,correlation,tuple(investigations))


def preview_investigations(database,dataset_id,*,detected_at,service_id=None):
    snapshot=read_inputs(database,dataset_id,service_id=service_id)
    return investigate_snapshot(snapshot,detected_at=detected_at)
