"""Read-only G3.2 snapshot -> detector -> qualification composition."""
from collections import defaultdict
from app.application.detector_inputs import read_inputs
from app.domain.detection.oie import evaluate_stream
from app.domain.correlation.engine import correlate


def correlate_snapshot(snapshot, *, detected_at):
    groups=defaultdict(list)
    for o in snapshot.metrics:
        groups[o.stream.id].append(o)
    evaluations=(evaluation for stream in snapshot.streams
                 for evaluation in evaluate_stream(stream,groups[stream.id],detected_at=detected_at))
    return correlate(evaluations,snapshot.logs,snapshot.context_events,
                     service_names={(snapshot.dataset_id,i):name for i,name in snapshot.service_names},
                     detected_at=detected_at)


def preview_correlation(database,dataset_id,*,detected_at,service_id=None):
    """No analysis run, incident ID, persistence, hypotheses or actions."""
    snapshot=read_inputs(database,dataset_id,service_id=service_id)
    return correlate_snapshot(snapshot,detected_at=detected_at)
