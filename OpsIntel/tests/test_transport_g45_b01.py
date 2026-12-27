"""G45-B01: locked G1.5 §4.2 multipart JSON contract on migrated isolated DBs."""
import json
import pytest

# Reuse the approved HTTP fixtures, without modifying historical tests.
from test_transport_g44 import (
    api, imported, base, create, error, get, headers, post, records,
    select_dataset, unwrap, cpu, record,
)
from app.domain.ingestion import validation as v


def parts(raw, media="application/json", reverse=False, filename="events.json"):
    result=[("format",(None,"json")),("file",(filename,raw,media))]
    return result[::-1] if reverse else result


def upload(c,p,raw,media="application/json",reverse=False):
    return c.post(p+"/import-batches",headers=headers(c),files=parts(raw,media,reverse))


def snapshot(c,p):
    d=get(c,p)
    return (d["input_revision"],d["event_count"],get(c,p+"/import-batches")["total"],
            get(c,p+"/analysis-runs")["total"])


def payload(d,key="batch"):
    return records(d,key,[cpu(0,41),record("log","log",0,{"level":"info","message":"JSON file"})])


@pytest.mark.parametrize("media",["application/json","application/octet-stream","text/plain",
                                  "application/json; charset=UTF-8"])
@pytest.mark.parametrize("reverse",[False,True])
def test_json_file_accepts_exact_two_parts_in_either_order(imported,media,reverse):
    c,d,p,*_=imported
    before=snapshot(c,p)
    raw=json.dumps(payload(d),ensure_ascii=False).encode("utf-8")
    data=unwrap(upload(c,p,raw,media,reverse),201)
    assert data["accepted_count"]=="2" and data["duplicate_count"]=="0"
    assert not data["replayed"] and data["dataset_id"]==d
    assert snapshot(c,p)==(str(int(before[0])+1),"2","1","0")
    # Same normalized envelope submitted directly, regardless of field order
    # and whitespace, must return the original batch, not a second import.
    again=post(c,p+"/import-batches",payload(d),200)
    assert again["replayed"] and again["batch_id"]==data["batch_id"]
    assert snapshot(c,p)==(str(int(before[0])+1),"2","1","0")


def test_direct_then_multipart_replay_and_unchanged_precision(imported):
    c,d,p,*_=imported
    e=record("exact","metric",1,{"metric_key":"error_rate","representation":"count_ratio",
      "window_start":"2026-01-15T12:00:00Z","numerator_count":"1","denominator_count":"9007199254740993"})
    obj=records(d,"precise",[e])
    first=post(c,p+"/import-batches",obj)
    before=snapshot(c,p)
    r=c.post(p+"/import-batches",headers=headers(c),files=parts(json.dumps(obj),filename="../../ignored.json"))
    replay=unwrap(r,200)
    assert replay["replayed"] and replay["batch_id"]==first["batch_id"]
    assert get(c,p+"/metrics/observations")["items"][0]["data"]["denominator_count"]=="9007199254740993"
    assert snapshot(c,p)==before
    changed={**obj,"records":[{**e,"data":{**e["data"],"numerator_count":"2"}}]}
    error(upload(c,p,json.dumps(changed)),409,"batch_key_conflict")
    assert snapshot(c,p)==before


@pytest.mark.parametrize("variant",["missing_format","missing_file","duplicate_format","duplicate_file",
    "extra_source","extra_batch","extra_dataset","wrong_format","format_as_file","file_as_text"])
def test_json_upload_exact_shape_and_no_writes(imported,variant):
    c,d,p,*_=imported
    raw=json.dumps(payload(d))
    f=parts(raw)
    if variant=="missing_format": f=f[1:]
    elif variant=="missing_file": f=f[:1]
    elif variant=="duplicate_format": f.append(("format",(None,"json")))
    elif variant=="duplicate_file": f.append(f[1])
    elif variant=="extra_source": f.append(("source_key",(None,"source")))
    elif variant=="extra_batch": f.append(("batch_key",(None,"batch")))
    elif variant=="extra_dataset": f.append(("dataset_id",(None,d)))
    elif variant=="wrong_format": f[0]=("format",(None,"csv"))
    elif variant=="format_as_file": f[0]=("format",("format.txt","json","text/plain"))
    elif variant=="file_as_text": f[1]=("file",(None,raw))
    before=snapshot(c,p)
    error(c.post(p+"/import-batches",headers=headers(c),files=f),400,"malformed_multipart")
    assert snapshot(c,p)==before


@pytest.mark.parametrize("media,status,code",[
    ("text/csv",415,"unsupported_media_type"),
    ("application/zip",415,"unsupported_media_type"),
    ("application/json; charset=iso-8859-1",400,"invalid_encoding"),
    ("application/json; charset=utf-8; charset=utf-8",400,"malformed_multipart"),
    ("application/json; arbitrary=1",400,"invalid_encoding"),
])
def test_json_upload_file_media_is_strict(imported,media,status,code):
    c,d,p,*_=imported
    before=snapshot(c,p)
    error(upload(c,p,json.dumps(payload(d)),media),status,code)
    assert snapshot(c,p)==before


@pytest.mark.parametrize("variant,status,code",[
    ("duplicate_key",400,"malformed_json"), ("invalid_utf8",400,"invalid_encoding"),
    ("bom",400,"invalid_encoding"), ("invalid_json",400,"malformed_json"),
    ("nan",400,"malformed_json"), ("depth",400,"malformed_json"),
    ("wrong_dataset",422,"invalid_input"), ("wrong_schema",400,"unsupported_schema_version"),
    ("unknown_source",422,"unknown_source"), ("extra_envelope",422,"invalid_input"),
    ("too_many",413,"record_limit_exceeded"), ("above_payload_cap",413,"upload_too_large"),
    ("above_body_cap",413,"body_too_large"),
])
def test_json_file_reuses_canonical_validation_and_caps(imported,variant,status,code):
    c,d,p,*_=imported
    obj=payload(d)
    raw=json.dumps(obj).encode()
    if variant=="duplicate_key": raw=b'{"schema_version":1,"schema_version":1}'
    elif variant=="invalid_utf8": raw=b"\xff"
    elif variant=="bom": raw=b"\xef\xbb\xbf"+raw
    elif variant=="invalid_json": raw=b'{'
    elif variant=="nan": raw=b'{"schema_version":NaN}'
    elif variant=="depth": raw=b"["*17+b"]"*17
    elif variant=="wrong_dataset": raw=json.dumps({**obj,"dataset_id":str(int(d)+1)}).encode()
    elif variant=="wrong_schema": raw=json.dumps({**obj,"schema_version":2}).encode()
    elif variant=="unknown_source": raw=json.dumps({**obj,"source_key":"missing"}).encode()
    elif variant=="extra_envelope": raw=json.dumps({**obj,"path":"/tmp/never-read"}).encode()
    elif variant=="too_many": raw=json.dumps({**obj,"records":[{}]*5001}).encode()
    elif variant=="above_payload_cap": raw+=b" "*(v.MAX_PAYLOAD_BYTES+1-len(raw))
    elif variant=="above_body_cap": raw+=b" "*(v.MAX_BODY_BYTES+1-len(raw))
    before=snapshot(c,p)
    error(upload(c,p,raw),status,code)
    assert snapshot(c,p)==before


def test_exact_file_cap_and_rejected_batch_replay(imported):
    c,d,p,*_=imported
    obj=payload(d)
    raw=json.dumps(obj).encode()
    # An exact 1MiB file including valid JSON whitespace is permitted. No
    # normalization or truncation by transport before canonical ingestion.
    raw+=b" "*(v.MAX_PAYLOAD_BYTES-len(raw))
    assert unwrap(upload(c,p,raw),201)["accepted_count"]=="2"
    before=snapshot(c,p)
    conflict=records(d,"conflict",[cpu(0,99)])
    first=error(upload(c,p,json.dumps(conflict)),409,"event_key_conflict")
    replay=error(c.post(p+"/import-batches",headers=headers(c),json=conflict),409,"event_key_conflict")
    assert replay["batch"]["replayed"] and replay["batch"]["batch_id"]==first["batch"]["batch_id"]
    assert snapshot(c,p)==(before[0],before[1],str(int(before[2])+1),before[3])


def test_stale_selection_and_multipart_security(imported):
    c,d,p,*_=imported
    raw=json.dumps(payload(d))
    before=snapshot(c,p)
    error(c.post(p+"/import-batches",files=parts(raw)),403,"origin_not_allowed")
    error(c.post(p+"/import-batches",headers={"Origin":"http://127.0.0.1:8000"},files=parts(raw)),403,"csrf_invalid")
    assert snapshot(c,p)==before
    other=create(c,"other")["id"]; select_dataset(c,other)
    error(upload(c,p,raw),409,"active_dataset_changed")
    assert snapshot(c,p)==before and get(c,base(other))["event_count"]=="0"


def test_strict_framing_no_early_closing_or_trailing_data(imported):
    c,d,p,*_=imported
    raw=json.dumps(payload(d)).encode()
    multipart=(b'--z\r\nContent-Disposition: form-data; name="format"\r\n\r\njson\r\n'
       b'--z\r\nContent-Disposition: form-data; name="file"; filename="test.json"\r\n'
       b'Content-Type: application/json\r\n\r\n'+raw+b'\r\n--z--\r\n')
    h={**headers(c),"Content-Type":"multipart/form-data; boundary=z"}
    before=snapshot(c,p)
    for malformed in (multipart[:-5],multipart+b".unexpected", multipart+b"hidden\r\n--z--\r\n"):
        error(c.post(p+"/import-batches",headers=h,content=malformed),400,"malformed_multipart")
        assert snapshot(c,p)==before
    # Correct closing boundary without optional terminal CRLF.
    assert unwrap(c.post(p+"/import-batches",headers=h,content=multipart[:-2]),201)["accepted_count"]=="2"
