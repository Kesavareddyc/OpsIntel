import copy
import csv
import io
import json
from datetime import timezone
from decimal import Decimal

import pytest

from app.domain.ingestion import validation as v
from app.domain.ingestion.normalize import (
    CSV_HEADER, parse_json_batch, parse_csv_batch, MetricData, LogData, DeploymentData,
    OperationalData,
)

TIME="2026-12-19T15:01:00Z"
START="2026-12-19T15:00:00Z"
DATASET=1


def metric(data=None, **changes):
    r={"service_key":"order","external_event_key":"e","kind":"metric","event_at":TIME,
       "data":{"metric_key":"cpu_usage","representation":"gauge","scalar_value":95} if data is None else data}
    r.update(changes)
    return r


def event(kind,data,**changes):
    return metric(data,kind=kind,**changes)


def envelope(records=None,**changes):
    d={"schema_version":1,"dataset_id":"1","source_key":"source","batch_key":"batch",
       "records":[metric()] if records is None else records}
    d.update(changes)
    return d


def raw(obj):
    return json.dumps(obj,ensure_ascii=True,separators=(",",":"),allow_nan=True).encode()


def parse(records=None,**changes):
    return parse_json_batch(raw(envelope(records,**changes)),dataset_id=1)


def bad(code, func, *args, **kwargs):
    with pytest.raises(v.ContractError) as exc:
        func(*args,**kwargs)
    assert exc.value.code==code
    assert len(exc.value.details)==1
    return exc.value


def ratio(**kw):
    result={"metric_key":"error_rate","representation":"count_ratio","window_start":START,
            "numerator_count":35,"denominator_count":100}
    result.update(kw)
    return result


def mean(**kw):
    result={"metric_key":"response_time","representation":"sample_mean","window_start":START,
            "total_value":450000,"sample_count":100}
    result.update(kw)
    return result


def gauge(**kw):
    result={"metric_key":"cpu_usage","representation":"gauge","scalar_value":95}
    result.update(kw)
    return result


def test_mixed_typed_batch_and_verbatim_log_code():
    records=[
        metric(gauge()),
        metric(ratio(numerator_count="9007199254740993",denominator_count=2**63-1),external_event_key="ratio"),
        metric(mean(),external_event_key="latency"),
        event("log",{"level":"error","message":"  Pool timeout\nactual text  ","error_code":"POOL_TIMEOUT",
                     "trace_id":"Trace-A","context":{"dependency":"database","n":1.0}},external_event_key="Log-A"),
        event("deployment",{"version":" v2.8.0 ","deployment_status":"succeeded","metadata":{"x":[1,True,None]}},
              event_at=START,external_event_key="deploy"),
        event("operational",{"event_type":" CONFIG_CHANGE ","summary":" Config changed ","severity":"low"},
              external_event_key="op"),
    ]
    b=parse(records,source_key=" SOURCE ")
    assert b.source_key=="source" and b.dataset_id==1
    assert len(b.records)==6
    assert isinstance(b.records[0].data,MetricData)
    assert b.records[1].data.numerator_count==9007199254740993
    assert b.records[1].data.denominator_count==2**63-1
    assert b.records[2].data.total_value==450000.0
    log=b.records[3].data
    assert isinstance(log,LogData) and log.error_code=="POOL_TIMEOUT" and log.trace_id=="Trace-A"
    assert log.message=="  Pool timeout\nactual text  " and b.records[3].external_event_key=="Log-A"
    assert log.context.mapping()=={"dependency":"database","n":1}
    mapping=log.context.mapping(); mapping["dependency"]="changed"
    assert log.context.mapping()["dependency"]=="database"
    assert isinstance(b.records[4].data,DeploymentData) and b.records[4].data.version=="v2.8.0"
    assert isinstance(b.records[5].data,OperationalData) and b.records[5].data.event_type=="config_change"
    assert b.records[0].event_at.tzinfo==timezone.utc


def test_zero_samples_are_not_fabricated_points():
    b=parse([metric(ratio(numerator_count=0,denominator_count="0")),
             metric(mean(total_value=0,sample_count=0),external_event_key="m"),
             metric(gauge(metric_key="response_time",representation="reported_point",scalar_value=123),external_event_key="p")])
    a,m,p=[r.data for r in b.records]
    assert a.denominator_count==0 and a.scalar_value is None
    assert m.sample_count==0 and m.total_value==0.0 and m.scalar_value is None
    assert p.scalar_value==123.0 and p.sample_count is None and p.total_value is None


@pytest.mark.parametrize("record",[
    metric(gauge(scalar_value=-1)),metric(gauge(scalar_value=101)),metric(gauge(scalar_value=True)),
    metric(gauge(scalar_value="95")),metric(gauge(scalar_value=None)),metric(gauge(scalar_value=float("inf"))),
    metric(gauge(window_start=START)),metric(gauge(sample_count=0)),metric(gauge(unit="percent")),
    metric(gauge(metric_key="db_connections",scalar_value=1.5)),
    metric(gauge(metric_key="db_connections",scalar_value=-1)),
    metric(gauge(metric_key="db_connections",scalar_value=9007199254740993)),
    metric(gauge(metric_key="error_rate",representation="reported_point",scalar_value=101)),
    metric(gauge(metric_key="response_time",representation="reported_point",scalar_value=-1)),
    metric(ratio(numerator_count=101)),metric(ratio(numerator_count=-1)),
    metric(ratio(denominator_count=2**63)),metric(ratio(numerator_count=1.0)),
    metric(ratio(numerator_count=True)),metric(ratio(numerator_count="01")),
    metric(ratio(numerator_count="+1")),metric(ratio(numerator_count="1e0")),
    metric(ratio(numerator_count=" 1")),metric(ratio(denominator_count=None)),
    metric(ratio(window_start=TIME)),metric(ratio(window_start="2026-12-19T15:02:00Z")),
    metric(ratio(scalar_value=0)),metric(mean(total_value=-1)),
    metric(mean(total_value=1,sample_count=0)),metric(mean(total_value="12")),
    metric(mean(sample_count=0.0)),metric(mean(sample_count=2**63)),metric(mean(denominator_count=1)),
    metric(gauge(),event_at="2026-12-19T15:01:00"),
    metric(gauge(),external_event_key=" e"),metric(gauge(),external_event_key="e\n"),
    metric(gauge(),external_event_key="x"*129),metric(gauge(),service_key="Å"),
    event("log",{"level":"WARNING","message":"test"}),event("log",{"level":"error","message":"  "}),
    event("log",{"level":"error","message":"x"*4097}),event("log",{"level":"error","message":"x","error_code":"x"*129}),
    event("log",{"level":"error","message":"x","context":[]}),
    event("deployment",{"version":""}),event("deployment",{"version":"v","deployment_status":"done"}),
    event("deployment",{"version":"v","summary":"x"*2001}),
    event("operational",{"event_type":"restart","summary":"s","severity":"warning"}),
    event("operational",{"event_type":"foo bar","summary":"s"}),
    event("operational",{"event_type":"restart","summary":"s","command":"run"}),
    event("metric",{"metric_key":"cpu_usage","representation":"gauge"}),
    event("unknown",{}),metric(gauge(),arbitrary_source="https://example.test"),
])
def test_invalid_typed_record_rejected(record):
    with pytest.raises(v.ContractError) as exc:
        parse([record])
    # inf token rejected earlier in raw JSON; other failures are indexed.
    assert exc.value.code in ("invalid_input","malformed_json","unsupported_semantic")
    if exc.value.code!="malformed_json":
        assert exc.value.field.startswith("records[0]")


@pytest.mark.parametrize("timestamp",[
    "2026-12-19T15:01:00.1234567Z","2026-02-30T12:00:00Z",
    "2026-12-19 15:01:00Z","2026-12-19T15:01Z",
    "2026-12-19T25:01:00Z","2026-12-19T15:01:60Z","2026-12-19T15:01:00+01:60",
    "2026-12-19T15:01:00+24:00","2026-12-19T15:01:00z","2026-12-19T15:01:00Z\n",
    "0001-01-01T00:00:00+01:00","0001-01-02T00:00:00Z","9999-12-31T23:59:59.999999Z",
    "9999-12-31T23:59:59-01:00","2026-12-19",
])
def test_invalid_time_explicit_utc_arithmetic(timestamp):
    bad("invalid_input",parse,[metric(event_at=timestamp)])


def test_offset_normalization_precision_and_hash_equivalence():
    a=parse([metric(gauge(scalar_value=95),event_at="2026-12-19T15:01:00.123456Z")])
    b=parse([metric(gauge(scalar_value=95.0,window_start=None),service_key=" ORDER ",
                    event_at="2026-12-19T20:31:00.123456+05:30")])
    assert a.payload_digest==b.payload_digest
    assert a.records[0].event_at==b.records[0].event_at
    assert v.utc_text(b.records[0].event_at)=="2026-12-19T15:01:00.123456Z"


def test_batch_order_multiplicity_scope_and_key_identity():
    a,b=metric(),metric(external_event_key="second")
    first=parse([a,b])
    assert first.payload_digest!=parse([b,a]).payload_digest
    assert first.payload_digest!=parse([a,b,b]).payload_digest
    assert len(parse([a,a]).records)==2  # duplicates preserved for G2.4
    assert first.payload_digest==parse([a,b],batch_key="different").payload_digest
    assert first.payload_digest!=parse([a,b],source_key="another").payload_digest
    other=parse_json_batch(raw(envelope([a,b],dataset_id="2")),dataset_id=2)
    assert first.payload_digest!=other.payload_digest
    assert first.payload_digest!=parse([a,metric(external_event_key="Second")]).payload_digest


def test_exact_decimal_identity_and_storage_boundaries():
    body=raw(envelope([metric(gauge(scalar_value=95))]))
    equal=body.replace(b'"scalar_value":95',b'"scalar_value":9.5000e1')
    assert parse_json_batch(body,dataset_id=1).payload_digest==parse_json_batch(equal,dataset_id=1).payload_digest
    # Reject before rounding a value barely outside a semantic bound.
    barely=body.replace(b'"scalar_value":95',b'"scalar_value":100.000000000000000001')
    bad("invalid_input",parse_json_batch,barely,dataset_id=1)
    for token in (b"1e9999",b"1e-9999",b"-1e-9999"):
        bad("invalid_input",parse_json_batch,body.replace(b'"scalar_value":95',b'"scalar_value":'+token),dataset_id=1)
    # Batch decimal identity retains distinct values even when float storage rounds
    # identically; changed invalid input cannot masquerade as a valid retry.
    custom=raw(envelope([metric(gauge(metric_key="custom",representation="reported_point",scalar_value=100))]))
    changed=custom.replace(b'"scalar_value":100',b'"scalar_value":100.000000000000000001')
    a=parse_json_batch(custom,dataset_id=1); b=parse_json_batch(changed,dataset_id=1)
    assert a.records[0].data.scalar_value==b.records[0].data.scalar_value
    assert a.payload_digest!=b.payload_digest


@pytest.mark.parametrize("body,code",[
    (b'{"schema_version":1,"schema_version":1}',"malformed_json"),
    (b'{"a":{"b":1,"b":2}}',"malformed_json"),
    (b'{"a":NaN}',"malformed_json"),(b'{"a":Infinity}',"malformed_json"),
    (b'{"a":-Infinity}',"malformed_json"),(b'{"a":1,}',"malformed_json"),
    (b'\xef\xbb\xbf{}',"invalid_encoding"),(b'{"a":"\xff"}',"invalid_encoding"),
    (b'['*1500+b']'*1500,"malformed_json"),
])
def test_strict_raw_json_error_classes(body,code):
    bad(code,parse_json_batch,body,dataset_id=1)


@pytest.mark.parametrize("changes,code",[
    ({"dataset_id":1},"invalid_input"),({"dataset_id":"01"},"invalid_input"),
    ({"dataset_id":"2"},"invalid_input"),({"dataset_id":"9223372036854775808"},"invalid_input"),
    ({"schema_version":2},"unsupported_schema_version"),({"schema_version":True},"unsupported_schema_version"),
    ({"schema_version":1.0},"unsupported_schema_version"),({"records":[]},"invalid_input"),
    ({"records":{}},"invalid_input"),({"batch_key":" x"},"invalid_input"),
    ({"source_key":"https://example.test"},"invalid_input"),({"file":"/some/path"},"invalid_input"),
])
def test_invalid_envelope(changes,code):
    bad(code,parse_json_batch,raw(envelope(**changes)),dataset_id=1)


def test_json_count_token_exact_integer_vs_float_exponent():
    body=raw(envelope([metric(ratio(numerator_count=1))]))
    for token in (b"1.0",b"1e0",b"true",b"-1",b"9223372036854775808"):
        wrong=body.replace(b'"numerator_count":1',b'"numerator_count":'+token)
        assert bad("invalid_input",parse_json_batch,wrong,dataset_id=1).field.endswith("numerator_count")
    max_body=raw(envelope([metric(ratio(numerator_count=2**63-1,denominator_count=2**63-1))]))
    assert parse_json_batch(max_body,dataset_id=1).records[0].data.numerator_count==2**63-1


def test_metadata_canonical_bytes_depth_and_size():
    # Canonical UTF-8 object max 8192 bytes including structural punctuation.
    value={"x":"é"*4092}
    assert len(v.json_object(value,"context").encoded)==8192
    bad("invalid_input",v.json_object,{"x":"é"*4093},"context")
    def nested(n):
        out=1
        for _ in range(n):
            out={"a":out}
        return out
    assert v.json_object(nested(8),"context")
    bad("invalid_input",v.json_object,nested(9),"context")
    bad("invalid_input",v.json_object,{"x":"\ud800"},"context")
    a=parse([event("log",{"level":"error","message":"m","context":{"b":1,"a":True},"trace_id":None})])
    b=parse([event("log",{"message":"m","level":"error","context":{"a":True,"b":1.0}})])
    assert a.payload_digest==b.payload_digest
    c=parse([event("log",{"message":"m","level":"error","context":{"a":1,"b":1}})])
    assert a.payload_digest!=c.payload_digest


def test_json_byte_and_record_caps():
    body=raw(envelope())
    exact=body+b" "*(v.MAX_PAYLOAD_BYTES-len(body))
    assert len(exact)==v.MAX_PAYLOAD_BYTES and len(parse_json_batch(exact,dataset_id=1).records)==1
    bad("upload_too_large",parse_json_batch,exact+b" ",dataset_id=1)
    tiny=metric(gauge(metric_key="cpu_usage",scalar_value=0),service_key="s",external_event_key="x")
    many=raw(envelope([tiny]*5000))
    assert len(many)<=v.MAX_PAYLOAD_BYTES
    assert len(parse_json_batch(many,dataset_id=1).records)==5000
    too_many=raw(envelope([tiny]*5001))
    assert len(too_many)<=v.MAX_PAYLOAD_BYTES
    bad("record_limit_exceeded",parse_json_batch,too_many,dataset_id=1)


def csv_bytes(rows):
    handle=io.StringIO(newline="")
    writer=csv.writer(handle,lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    writer.writerows(rows)
    return handle.getvalue().encode()


def csv_parse(data,**kwargs):
    return parse_csv_batch(data,dataset_id=kwargs.pop("dataset_id",1),
                           source_key=kwargs.pop("source_key","source"),batch_key=kwargs.pop("batch_key","batch"),**kwargs)


GOOD_ROW=["order","cpu_usage","gauge",TIME,"","95","","","","","e"]
HEADER=(",".join(CSV_HEADER)+"\n").encode()


def test_csv_json_equivalent_for_all_metric_representations():
    rows=[GOOD_ROW,["order","error_rate","count_ratio",TIME,START,"","35","100","","","ratio"],
          ["order","response_time","sample_mean",TIME,START,"","","","450000","100","mean"]]
    b=csv_parse(csv_bytes(rows))
    a=parse([metric(),metric(ratio(),external_event_key="ratio"),metric(mean(),external_event_key="mean")])
    assert a.payload_digest==b.payload_digest
    assert a.records==b.records


def test_csv_derived_keys_and_exact_opaque_keys():
    row=GOOD_ROW.copy();row[-1]=""
    a=csv_parse(csv_bytes([row]))
    other=row.copy(); other[0]=" ORDER "; other[1]=" CPU_USAGE "; other[3]="2026-12-19T20:31:00+05:30"; other[5]="95.00"
    b=csv_parse(csv_bytes([other]))
    assert a.records[0].external_event_key==b.records[0].external_event_key
    assert a.records[0].external_event_key.startswith("csv-v1:")
    assert a.payload_digest==b.payload_digest
    changed=other.copy();changed[5]="96"
    c=csv_parse(csv_bytes([changed]))
    assert c.records[0].external_event_key==a.records[0].external_event_key
    assert c.payload_digest!=a.payload_digest  # G2.4 will reject existing changed content
    assert csv_parse(csv_bytes([row]),dataset_id=2).records[0].external_event_key!=a.records[0].external_event_key
    assert csv_parse(csv_bytes([row]),source_key="another").records[0].external_event_key!=a.records[0].external_event_key
    explicit=row.copy();explicit[-1]='opaque,"quoted"'
    assert csv_parse(csv_bytes([explicit])).records[0].external_event_key=='opaque,"quoted"'


@pytest.mark.parametrize("blob",[
    b"", b"service_key,wrong\n", HEADER+b"\n", HEADER+b"order,cpu_usage\n",
    HEADER+b'ord"er,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\n',
    HEADER+b'"order"x,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\n',
    HEADER+b'"order,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\n',
    HEADER+b'"or\nder",cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\n',
    HEADER+b'order,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\n\n',
    HEADER+b'order,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\r',
    HEADER+b'ord\ter,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,e\n',
    b'\xef\xbb\xbf'+HEADER,b'\xff'+HEADER,
])
def test_malformed_csv_raw(blob):
    with pytest.raises(v.ContractError) as exc:
        csv_parse(blob)
    assert exc.value.code in ("malformed_csv","invalid_encoding")


@pytest.mark.parametrize("index,value",[(0,"bad key"),(2,"unknown"),(3,"2026-12-19T15:01:00"),
    (4,START),(5,""),(5,"95%"),(5,"1,000"),(5,"1e9999"),(5,"01"),(6,"1"),(10," e"),(10," ")])
def test_invalid_csv_metric_cells(index,value):
    row=GOOD_ROW.copy();row[index]=value
    bad("invalid_input",csv_parse,csv_bytes([row]))


def test_csv_count_and_record_budget():
    row=["order","error_rate","count_ratio",TIME,START,"","9007199254740993","9223372036854775807","","","e"]
    data=csv_parse(csv_bytes([row])).records[0].data
    assert data.numerator_count==9007199254740993 and data.denominator_count==2**63-1
    for invalid in ("1.0","1e0","+1","01","9223372036854775808"):
        a=row.copy();a[6]=invalid;bad("invalid_input",csv_parse,csv_bytes([a]))
    bad("invalid_input",csv_parse,HEADER)
    assert len(csv_parse(csv_bytes([GOOD_ROW]*5000)).records)==5000
    bad("record_limit_exceeded",csv_parse,csv_bytes([GOOD_ROW]*5001))
    bad("upload_too_large",csv_parse,b"x"*(v.MAX_PAYLOAD_BYTES+1))


def test_json_nesting_scanner_ignores_escaped_quotes_brackets_in_messages():
    message='literal "quoted" text with \\ and '+'['*300+'{'*50
    assert parse([event("log",{"level":"info","message":message})]).records[0].data.message==message


def test_metadata_integral_decimal_preserves_large_exact_value():
    b=raw(envelope([event("log",{"level":"info","message":"m","context":{"value":9007199254740993}})]))
    a=parse_json_batch(b,dataset_id=1)
    c=parse_json_batch(b.replace(b'9007199254740993',b'9007199254740993.0'),dataset_id=1)
    assert a.records[0].data.context.mapping()["value"]==9007199254740993
    assert c.payload_digest==a.payload_digest


def test_csv_large_valid_numeric_token_still_within_file_cap():
    # Decimal storage value is exactly 95; trailing zeros aren't different content.
    row=GOOD_ROW.copy(); row[5]="95."+"0"*140000
    result=csv_parse(csv_bytes([row]))
    assert result.payload_digest==csv_parse(csv_bytes([GOOD_ROW])).payload_digest


def test_nested_duplicate_key_with_escape_rejected():
    bad("malformed_json",v.strict_json,b'{"context":{"a":1,"\\u0061":2}}')
