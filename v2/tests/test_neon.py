"""Independent black-box contract acceptance tests for JJRY Hub v0.1 (Neon).

Strictly validates `.work/contract.md` through `create_app(tmp_path, testing=True)`
and `fastapi.testclient.TestClient`, without calling external services, touching
real business data, or assuming undocumented internal fields.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.flow import Config, run as run_flow
from app.server import create_app

HEADERS = {"X-JJRY": "1"}

REQUIRED_ITEM_FIELDS = {
    "id",
    "name",
    "sha",
    "width",
    "height",
    "post_id",
    "author_id",
    "annotations",
    "state",
    "error",
    "starred",
}
REQUIRED_RESULT_FIELDS = {"total", "ready", "shortage", "rows", "steps"}
REQUIRED_ROW_FIELDS = {"id", "status", "reason", "text", "rank"}
REQUIRED_DELIVERY_FIELDS = {
    "id",
    "name",
    "lane",
    "rev",
    "ready",
    "total",
    "sha256",
    "shared",
    "task_id",
    "media",
}
REQUIRED_SHARED_FIELDS = {"id", "name", "lane", "rev", "ready", "total", "sha256"}
VALID_ITEM_STATES = {"missing", "imported", "gbc", "failed", "unknown", "running"}
VALID_ROW_STATUSES = {"ready", "excluded", "missing", "review"}

OFFLINE_PROVENANCE_MARKERS = (
    "imported",
    "local",
    "offline",
    "manual",
    "rule",
    "edit",
    "sample",
    "导入",
    "本地",
    "离线",
    "人工",
    "规则",
    "样例",
    "无模型",
)


def _make_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Generate a deterministic, spec-compliant RGB PNG using stdlib only."""

    def chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    scanline = b"\x00" + bytes(rgb) * width
    idat = zlib.compress(scanline * height)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _lane_hash(result: dict[str, Any]) -> str:
    canonical = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _assert_error_response(resp) -> dict[str, Any]:
    assert 400 <= resp.status_code < 500, f"Expected 4xx error, got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert isinstance(body, dict) and isinstance(body.get("detail"), str) and body["detail"].strip()
    return body


def _assert_valid_webp(data: bytes) -> None:
    assert len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP", "Invalid WebP payload"


def _assert_task_shape(task: dict[str, Any]) -> None:
    for key in ("id", "name", "rev", "items", "config", "results", "messages"):
        assert key in task, f"Missing Task key: {key}"
    assert isinstance(task["id"], str) and task["id"]
    assert isinstance(task["rev"], int)
    assert isinstance(task["items"], list)
    assert isinstance(task["messages"], list)

    seen_ids: set[str] = set()
    for item in task["items"]:
        assert REQUIRED_ITEM_FIELDS.issubset(item.keys()), f"Missing Item fields: {REQUIRED_ITEM_FIELDS - set(item)}"
        assert isinstance(item["id"], str) and item["id"]
        assert item["id"] not in seen_ids, f"Duplicate item.id in task: {item['id']}"
        seen_ids.add(item["id"])
        assert isinstance(item["sha"], str) and len(item["sha"]) == 64
        assert isinstance(item["width"], int) and item["width"] > 0
        assert isinstance(item["height"], int) and item["height"] > 0
        assert item["state"] in VALID_ITEM_STATES
        assert isinstance(item["error"], str)
        assert isinstance(item["starred"], bool)
        assert isinstance(item["annotations"], list)

    for lane in ("A", "B"):
        assert lane in task["results"], f"Missing results[{lane}]"
        res = task["results"][lane]
        assert REQUIRED_RESULT_FIELDS.issubset(res.keys())
        assert isinstance(res["total"], int) and res["total"] >= 0
        assert isinstance(res["ready"], int) and 0 <= res["ready"] <= res["total"]
        assert isinstance(res["shortage"], int) and res["shortage"] >= 0
        assert isinstance(res["steps"], list)
        assert isinstance(res["rows"], list)
        assert len(res["rows"]) == res["total"]
        for row in res["rows"]:
            assert REQUIRED_ROW_FIELDS.issubset(row.keys())
            assert row["status"] in VALID_ROW_STATUSES
            assert isinstance(row["reason"], str)
            assert isinstance(row["text"], str)
            if row["status"] == "ready":
                assert isinstance(row["rank"], int) and row["rank"] >= 1
            else:
                assert row["rank"] is None
                assert row["reason"].strip(), f"Non-ready row must explain reason: {row}"


def _assert_delivery_shape(delivery: dict[str, Any]) -> None:
    assert REQUIRED_DELIVERY_FIELDS.issubset(delivery.keys())
    assert isinstance(delivery["id"], str) and delivery["id"]
    assert delivery["lane"] in ("A", "B")
    assert isinstance(delivery["rev"], int)
    assert isinstance(delivery["ready"], int) and delivery["ready"] >= 0
    assert isinstance(delivery["total"], int) and delivery["total"] >= delivery["ready"]
    assert isinstance(delivery["sha256"], str) and len(delivery["sha256"]) == 64
    assert isinstance(delivery["shared"], bool)
    assert isinstance(delivery["media"], bool)


def _find_key_values(obj: Any, target_key: str) -> list[Any]:
    found: list[Any] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == target_key:
                found.append(v)
            found.extend(_find_key_values(v, target_key))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_find_key_values(item, target_key))
    return found


def _iter_strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_strings(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_strings(item)


def _read_zip_texts(zip_bytes: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        return {
            name: zf.read(name).decode("utf-8")
            for name in sorted(zf.namelist())
            if name.startswith("items/") and name.endswith(".txt")
        }


def _three_image_sidecar_fixture() -> tuple[list[tuple[str, tuple[str, bytes, str]]], dict[str, bytes]]:
    """Three deterministic images (纸船 / 茶碗 / 花束) with sidecars: 2/3 ready on A, 3/3 ready on B."""
    boat_png = _make_png(24, 18, (230, 225, 215))
    bowl_png = _make_png(20, 20, (90, 140, 130))
    bouquet_png = _make_png(18, 26, (240, 210, 220))

    boat_sidecar = {
        "annotations": [
            {
                "kind": "entity",
                "text": "纸船, 折纸, 纸船",
                "vertex": "v1",
                "bbox": [0.1, 0.1, 0.6, 0.6],
                "links": [],
            },
            {
                "kind": "image",
                "text": "木桌上的白色纸船",
                "vertex": "",
                "bbox": None,
                "links": [],
            },
        ],
        "camera_serial": "SN-PRIVATE-999",
        "local_path": "C:/Users/SecretVault/originals/boat.png",
    }
    bowl_sidecar = {
        "annotations": [
            {
                "kind": "entity",
                "text": "茶碗, 瓷器",
                "vertex": "v1",
                "bbox": [0.2, 0.2, 0.8, 0.8],
                "links": [],
            },
            {
                "kind": "image",
                "text": "青釉茶碗, 置于木桌",
                "vertex": "",
                "bbox": None,
                "links": [],
            },
        ],
        "camera_serial": "SN-PRIVATE-998",
        "local_path": "C:/Users/SecretVault/originals/bowl.png",
    }
    bouquet_sidecar = {
        "annotations": [
            {
                "kind": "entity",
                "text": "水印",
                "vertex": "v1",
                "bbox": [0.0, 0.0, 0.2, 0.2],
                "links": [],
            },
            {
                "kind": "image",
                "text": "一束白色花束",
                "vertex": "",
                "bbox": None,
                "links": [],
            },
        ],
    }

    files = [
        ("files", ("boat.png", boat_png, "image/png")),
        ("files", ("boat.json", json.dumps(boat_sidecar, ensure_ascii=False).encode("utf-8"), "application/json")),
        ("files", ("bowl.png", bowl_png, "image/png")),
        ("files", ("bowl.json", json.dumps(bowl_sidecar, ensure_ascii=False).encode("utf-8"), "application/json")),
        ("files", ("bouquet.png", bouquet_png, "image/png")),
        (
            "files",
            ("bouquet.json", json.dumps(bouquet_sidecar, ensure_ascii=False).encode("utf-8"), "application/json"),
        ),
    ]
    originals = {"boat.png": boat_png, "bowl.png": bowl_png, "bouquet.png": bouquet_png}
    return files, originals


def test_sample_three_images_reopen_and_restart_persistence(tmp_path: Path) -> None:
    """Built-in 3-image sample loads offline, serves WebP previews, switches, and survives restart reopen."""
    with TestClient(create_app(tmp_path, testing=True)) as client:
        st0 = client.get("/api/state")
        assert st0.status_code == 200
        state0 = st0.json()
        for key in ("tasks", "deliveries", "gbc", "model", "calls"):
            assert key in state0
        assert isinstance(state0["gbc"], bool)
        assert isinstance(state0["model"], str)
        assert state0["calls"]["vision"] == 0
        assert state0["calls"]["plans"] == 0

        # Mutating endpoint without X-JJRY: 1 must be rejected.
        _assert_error_response(client.post("/api/sample"))
        assert client.get("/api/state").json()["tasks"] == []

        r_sample = client.post("/api/sample", headers=HEADERS)
        assert r_sample.status_code == 200, r_sample.text
        sample = r_sample.json()
        _assert_task_shape(sample)
        assert len(sample["items"]) == 3
        assert sample["results"]["A"]["total"] == 3
        assert sample["results"]["B"]["total"] == 3

        for item in sample["items"]:
            img_r = client.get(f"/api/images/{item['id']}")
            assert img_r.status_code == 200
            assert img_r.headers.get("content-type", "").startswith("image/webp")
            _assert_valid_webp(img_r.content)

        # Star first item, create a second distinct task via import, then switch back to sample.
        first_id = sample["items"][0]["id"]
        was_starred = sample["items"][0]["starred"]
        r_star = client.post(
            f"/api/tasks/{sample['id']}/star",
            headers=HEADERS,
            json={"rev": sample["rev"], "item_id": first_id},
        )
        assert r_star.status_code == 200, r_star.text
        sample_after = r_star.json()
        _assert_task_shape(sample_after)
        assert next(i for i in sample_after["items"] if i["id"] == first_id)["starred"] is (not was_starred)
        sample_a_hash = _lane_hash(sample_after["results"]["A"])
        sample_b_hash = _lane_hash(sample_after["results"]["B"])

        extra_png = _make_png(12, 12, (10, 20, 30))
        r_imp = client.post(
            "/api/import",
            headers=HEADERS,
            files=[("files", ("extra.png", extra_png, "image/png"))],
            data={"name": "切换用任务"},
        )
        assert r_imp.status_code == 200, r_imp.text
        other_id = r_imp.json()["id"]
        assert other_id != sample["id"]

        state1 = client.get("/api/state").json()
        task_ids = {t["id"] for t in state1["tasks"]}
        assert {sample["id"], other_id}.issubset(task_ids)
        assert state1["calls"]["vision"] == 0
        assert state1["calls"]["plans"] == 0

        reopened = client.get(f"/api/tasks/{sample['id']}").json()
        assert reopened["rev"] == sample_after["rev"]
        assert next(i for i in reopened["items"] if i["id"] == first_id)["starred"] is (not was_starred)
        assert _lane_hash(reopened["results"]["A"]) == sample_a_hash
        assert _lane_hash(reopened["results"]["B"]) == sample_b_hash

    # Reopen from scratch against the same SQLite workspace directory.
    with TestClient(create_app(tmp_path, testing=True)) as client2:
        state2 = client2.get("/api/state").json()
        by_id = {t["id"]: t for t in state2["tasks"]}
        assert sample["id"] in by_id
        assert by_id[sample["id"]]["rev"] == sample_after["rev"]
        assert by_id[sample["id"]]["count"] == 3
        assert state2["calls"]["vision"] == 0
        assert state2["calls"]["plans"] == 0

        reloaded = client2.get(f"/api/tasks/{sample['id']}").json()
        _assert_task_shape(reloaded)
        assert reloaded["rev"] == sample_after["rev"]
        assert next(i for i in reloaded["items"] if i["id"] == first_id)["starred"] is (not was_starred)
        assert _lane_hash(reloaded["results"]["A"]) == sample_a_hash
        assert _lane_hash(reloaded["results"]["B"]) == sample_b_hash
        img_after = client2.get(f"/api/images/{first_id}")
        assert img_after.status_code == 200
        _assert_valid_webp(img_after.content)


def test_edit_lane_b_take_1_preserves_lane_a_hash_and_frozen_zip(tmp_path: Path) -> None:
    """Modifying B (take=1, shortage, B-only edit) must leave Lane A hash and frozen A ZIP byte-identical."""
    with TestClient(create_app(tmp_path, testing=True)) as client:
        # 1) Verify on built-in 3-image sample.
        sample = client.post("/api/sample", headers=HEADERS).json()
        sample_a_hash = _lane_hash(sample["results"]["A"])
        cfg_s = copy.deepcopy(sample["config"])
        cfg_s["B"]["take"] = 1
        r_s_edit = client.post(
            f"/api/tasks/{sample['id']}/edit",
            headers=HEADERS,
            json={"rev": sample["rev"], "config": cfg_s},
        )
        assert r_s_edit.status_code == 200, r_s_edit.text
        sample_edited = r_s_edit.json()
        assert sample_edited["rev"] > sample["rev"]
        assert _lane_hash(sample_edited["results"]["A"]) == sample_a_hash
        assert sample_edited["results"]["B"]["ready"] <= 1

        # 2) Verify on deterministic 3-image fixture (A: 2/3 ready, B: 3/3 ready).
        files, _ = _three_image_sidecar_fixture()
        t0 = client.post("/api/import", headers=HEADERS, files=files, data={"name": "三图A不变性"}).json()
        _assert_task_shape(t0)
        assert t0["results"]["A"]["total"] == 3 and t0["results"]["A"]["ready"] == 2
        assert t0["results"]["B"]["total"] == 3 and t0["results"]["B"]["ready"] == 3

        a_hash_before = _lane_hash(t0["results"]["A"])

        # Freeze A before changing B.
        d_a1 = client.post(
            f"/api/tasks/{t0['id']}/freeze",
            headers=HEADERS,
            json={"rev": t0["rev"], "lane": "A", "media": False},
        ).json()
        _assert_delivery_shape(d_a1)
        zip_a1 = client.get(f"/api/deliveries/{d_a1['id']}/zip").content
        assert _sha256(zip_a1) == d_a1["sha256"]

        # Refresh rev and mutate ONLY Lane B: take=1.
        t_cur = client.get(f"/api/tasks/{t0['id']}").json()
        cfg1 = copy.deepcopy(t_cur["config"])
        cfg1["B"]["take"] = 1
        r1 = client.post(
            f"/api/tasks/{t0['id']}/edit",
            headers=HEADERS,
            json={"rev": t_cur["rev"], "config": cfg1},
        )
        assert r1.status_code == 200, r1.text
        t1 = r1.json()
        _assert_task_shape(t1)
        assert t1["rev"] > t_cur["rev"]
        assert _lane_hash(t1["results"]["A"]) == a_hash_before, "Editing B take=1 mutated Lane A!"
        assert t1["results"]["B"]["ready"] == 1
        assert t1["results"]["B"]["shortage"] == 0
        non_ready_b = [row for row in t1["results"]["B"]["rows"] if row["status"] != "ready"]
        assert len(non_ready_b) == 2
        assert all(row["reason"].strip() for row in non_ready_b)

        # Mutate B again: take=5 (shortage=2) + per-item B-only text edit.
        cfg2 = copy.deepcopy(t1["config"])
        cfg2["B"]["take"] = 5
        first_item_id = t1["items"][0]["id"]
        edits = dict(cfg2.get("edits") or {})
        edits[first_item_id] = {"B": "人工B单轨改写描述"}
        cfg2["edits"] = edits
        r2 = client.post(
            f"/api/tasks/{t0['id']}/edit",
            headers=HEADERS,
            json={"rev": t1["rev"], "config": cfg2},
        )
        assert r2.status_code == 200, r2.text
        t2 = r2.json()
        assert _lane_hash(t2["results"]["A"]) == a_hash_before, "B-only edit mutated Lane A!"
        assert t2["results"]["B"]["ready"] == 3
        assert t2["results"]["B"]["shortage"] == 2
        b_row0 = next(row for row in t2["results"]["B"]["rows"] if row["id"] == first_item_id)
        assert b_row0["text"] == "人工B单轨改写描述"

        # Existing frozen A ZIP must remain byte-for-byte immutable.
        zip_a1_again = client.get(f"/api/deliveries/{d_a1['id']}/zip").content
        assert zip_a1_again == zip_a1

        # Re-freezing A after B edits must yield identical item .txt outputs.
        d_a2 = client.post(
            f"/api/tasks/{t0['id']}/freeze",
            headers=HEADERS,
            json={"rev": t2["rev"], "lane": "A", "media": False},
        ).json()
        zip_a2 = client.get(f"/api/deliveries/{d_a2['id']}/zip").content
        assert _read_zip_texts(zip_a2) == _read_zip_texts(zip_a1)


def test_zip_real_artifacts_provenance_privacy_and_media_boundary(tmp_path: Path) -> None:
    """Frozen ZIP has real ready artifacts, provenance labeling, drop reasons, no private leaks, and strict media boundary."""
    files, originals = _three_image_sidecar_fixture()
    with TestClient(create_app(tmp_path, testing=True)) as client:
        task = client.post("/api/import", headers=HEADERS, files=files, data={"name": "三图实包"}).json()
        _assert_task_shape(task)
        assert task["results"]["A"]["ready"] == 2 and task["results"]["A"]["total"] == 3

        # Verify clean tag dedupe on A and unsplit caption on B.
        by_name = {it["name"]: it["id"] for it in task["items"]}
        a_rows = {row["id"]: row for row in task["results"]["A"]["rows"]}
        b_rows = {row["id"]: row for row in task["results"]["B"]["rows"]}

        boat_a = a_rows[by_name["boat.png"]]
        assert boat_a["status"] == "ready"
        assert "纸船" in boat_a["text"] and "折纸" in boat_a["text"]
        assert boat_a["text"].count("纸船") == 1, "Duplicate entity tag was not deduplicated"
        assert "水印" not in boat_a["text"]

        bouquet_a = a_rows[by_name["bouquet.png"]]
        assert bouquet_a["status"] != "ready"
        assert bouquet_a["reason"].strip()

        bowl_b = b_rows[by_name["bowl.png"]]
        assert bowl_b["status"] == "ready"
        assert bowl_b["text"] == "青釉茶碗, 置于木桌", "Caption must not be split"

        # 1) Freeze Lane A without media.
        d_nomedia = client.post(
            f"/api/tasks/{task['id']}/freeze",
            headers=HEADERS,
            json={"rev": task["rev"], "lane": "A", "media": False},
        ).json()
        _assert_delivery_shape(d_nomedia)
        assert d_nomedia["lane"] == "A"
        assert d_nomedia["ready"] == 2
        assert d_nomedia["total"] == 3
        assert d_nomedia["media"] is False

        r_zip = client.get(f"/api/deliveries/{d_nomedia['id']}/zip")
        assert r_zip.status_code == 200
        zip_nomedia = r_zip.content
        assert _sha256(zip_nomedia) == d_nomedia["sha256"]

        with zipfile.ZipFile(io.BytesIO(zip_nomedia)) as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            assert "annotations.jsonl" in names

            txt_names = sorted(n for n in names if n.startswith("items/") and n.endswith(".txt"))
            assert len(txt_names) == 2
            assert all(re.fullmatch(r"items/\d{4}\.txt", n) for n in txt_names)

            ready_a_ordered = sorted(
                [r for r in task["results"]["A"]["rows"] if r["status"] == "ready"],
                key=lambda r: r["rank"],
            )
            txt_contents = [zf.read(n).decode("utf-8").strip() for n in txt_names]
            assert txt_contents == [r["text"].strip() for r in ready_a_ordered]

            media_names = [n for n in names if n.lower().endswith((".webp", ".png", ".jpg", ".jpeg"))]
            assert media_names == [], f"media=False ZIP must not include images: {media_names}"

            manifest_text = zf.read("manifest.json").decode("utf-8")
            manifest = json.loads(manifest_text)
            assert isinstance(manifest, dict)
            assert 2 in _find_key_values(manifest, "ready")
            assert 3 in _find_key_values(manifest, "total")
            assert bouquet_a["reason"] in manifest_text, "Excluded/missing reason missing from manifest.json"

            ann_text = zf.read("annotations.jsonl").decode("utf-8")
            ann_lines = [json.loads(line) for line in ann_text.splitlines() if line.strip()]
            assert len(ann_lines) >= 2

            # Provenance: offline imported package must label source and NEVER spoof GBC.
            assert not any(s.strip().lower() == "gbc" for s in _iter_strings(manifest))
            for rec in ann_lines:
                assert not any(s.strip().lower() == "gbc" for s in _iter_strings(rec))

            combined_provenance = (manifest_text + "\n" + ann_text).lower()
            assert any(marker in combined_provenance for marker in OFFLINE_PROVENANCE_MARKERS), (
                "ZIP manifest.json/annotations.jsonl must explicitly label offline/imported source provenance"
            )

            # Privacy: no original raw metadata and no private paths anywhere in the frozen ZIP.
            all_text = "\n".join([manifest_text, ann_text, *txt_contents])
            forbidden_tokens = (
                "SN-PRIVATE-999",
                "SN-PRIVATE-998",
                "SecretVault",
                str(tmp_path),
                str(tmp_path).replace("\\", "/"),
                json.dumps(str(tmp_path))[1:-1],
            )
            for forbidden in forbidden_tokens:
                assert forbidden not in all_text, f"Private metadata/path leaked into frozen ZIP: {forbidden}"

        # 2) Freeze Lane A WITH media -> derived WebP only, never original PNGs.
        t_now = client.get(f"/api/tasks/{task['id']}").json()
        d_media = client.post(
            f"/api/tasks/{task['id']}/freeze",
            headers=HEADERS,
            json={"rev": t_now["rev"], "lane": "A", "media": True},
        ).json()
        _assert_delivery_shape(d_media)
        assert d_media["media"] is True
        assert d_media["sha256"] != d_nomedia["sha256"]

        zip_media = client.get(f"/api/deliveries/{d_media['id']}/zip").content
        assert _sha256(zip_media) == d_media["sha256"]
        with zipfile.ZipFile(io.BytesIO(zip_media)) as zf:
            names = set(zf.namelist())
            txt_stems = sorted(n[:-4] for n in names if n.startswith("items/") and n.endswith(".txt"))
            webp_stems = sorted(n[:-5] for n in names if n.startswith("items/") and n.endswith(".webp"))
            assert len(txt_stems) == 2
            assert webp_stems == txt_stems
            assert not any(n.lower().endswith((".png", ".jpg", ".jpeg")) for n in names)
            raw_originals = set(originals.values())
            for stem in webp_stems:
                img_bytes = zf.read(f"{stem}.webp")
                _assert_valid_webp(img_bytes)
                assert img_bytes not in raw_originals

        # Raw task annotations archive must also download cleanly as a valid ZIP.
        r_raw = client.get(f"/api/tasks/{task['id']}/annotations.zip")
        assert r_raw.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_raw.content)) as zf:
            assert len(zf.namelist()) >= 1


def test_mcp_single_bundle_isolation_revocation_and_derived_media_only(tmp_path: Path) -> None:
    """MCP token is scoped to a single frozen delivery, serves derived WebP only, and fails immediately on revoke."""
    files, originals = _three_image_sidecar_fixture()
    with TestClient(create_app(tmp_path, testing=True)) as client:
        task = client.post("/api/import", headers=HEADERS, files=files, data={"name": "授权隔离"}).json()

        d_a = client.post(
            f"/api/tasks/{task['id']}/freeze",
            headers=HEADERS,
            json={"rev": task["rev"], "lane": "A", "media": False},
        ).json()
        t_cur = client.get(f"/api/tasks/{task['id']}").json()
        d_b = client.post(
            f"/api/tasks/{task['id']}/freeze",
            headers=HEADERS,
            json={"rev": t_cur["rev"], "lane": "B", "media": True},
        ).json()
        assert d_a["id"] != d_b["id"]

        # Unauthenticated / forged Bearer tokens must be rejected.
        _assert_error_response(client.get("/api/shared"))
        _assert_error_response(client.get("/api/shared/zip"))
        _assert_error_response(client.get("/api/shared", headers={"Authorization": "Bearer forged-token"}))
        _assert_error_response(client.get("/api/shared/zip", headers={"Authorization": "Bearer forged-token"}))

        # Sharing requires X-JJRY: 1.
        _assert_error_response(client.post(f"/api/deliveries/{d_a['id']}/share"))

        r_share_a = client.post(f"/api/deliveries/{d_a['id']}/share", headers=HEADERS)
        assert r_share_a.status_code == 200, r_share_a.text
        share_a = r_share_a.json()
        tok_a = share_a["token"]
        assert isinstance(tok_a, str) and tok_a
        assert isinstance(share_a.get("config"), dict)

        # Token must be shown once and never leaked via /api/state.
        state_text = client.get("/api/state").text
        assert tok_a not in state_text
        deliveries_by_id = {d["id"]: d for d in json.loads(state_text)["deliveries"]}
        assert deliveries_by_id[d_a["id"]]["shared"] is True
        assert deliveries_by_id[d_b["id"]]["shared"] is False

        r_share_b = client.post(f"/api/deliveries/{d_b['id']}/share", headers=HEADERS)
        assert r_share_b.status_code == 200, r_share_b.text
        tok_b = r_share_b.json()["token"]
        assert isinstance(tok_b, str) and tok_b and tok_b != tok_a

        # Single-bundle isolation: tok_a only sees d_a, tok_b only sees d_b.
        auth_a = {"Authorization": f"Bearer {tok_a}"}
        auth_b = {"Authorization": f"Bearer {tok_b}"}

        meta_a = client.get("/api/shared", headers=auth_a)
        assert meta_a.status_code == 200
        ma = meta_a.json()
        assert REQUIRED_SHARED_FIELDS.issubset(ma.keys())
        assert ma["id"] == d_a["id"] and ma["lane"] == "A" and ma["sha256"] == d_a["sha256"]
        assert ma["rev"] == d_a["rev"] and ma["ready"] == d_a["ready"] and ma["total"] == d_a["total"]
        assert "/" not in ma["name"] and "\\" not in ma["name"] and ".." not in ma["name"]

        zip_a_resp = client.get("/api/shared/zip", headers=auth_a)
        assert zip_a_resp.status_code == 200
        assert zip_a_resp.headers.get("X-Zip-SHA256") == d_a["sha256"]
        assert _sha256(zip_a_resp.content) == d_a["sha256"]

        meta_b = client.get("/api/shared", headers=auth_b)
        assert meta_b.status_code == 200
        mb = meta_b.json()
        assert mb["id"] == d_b["id"] and mb["lane"] == "B" and mb["sha256"] == d_b["sha256"]

        zip_b_resp = client.get("/api/shared/zip", headers=auth_b)
        assert zip_b_resp.status_code == 200
        assert zip_b_resp.headers.get("X-Zip-SHA256") == d_b["sha256"]
        assert _sha256(zip_b_resp.content) == d_b["sha256"]
        with zipfile.ZipFile(io.BytesIO(zip_b_resp.content)) as zf:
            names = zf.namelist()
            webps = [n for n in names if n.startswith("items/") and n.endswith(".webp")]
            assert len(webps) == 3
            assert not any(n.lower().endswith((".png", ".jpg", ".jpeg")) for n in names)
            raw_originals = set(originals.values())
            for w in webps:
                payload = zf.read(w)
                _assert_valid_webp(payload)
                assert payload not in raw_originals

        # Revoke requires X-JJRY: 1.
        _assert_error_response(client.delete(f"/api/deliveries/{d_a['id']}/share"))
        assert client.get("/api/shared", headers=auth_a).status_code == 200

        # Revoke d_a: tok_a must fail immediately while tok_b stays valid.
        r_rev = client.delete(f"/api/deliveries/{d_a['id']}/share", headers=HEADERS)
        assert r_rev.status_code == 200 and r_rev.json() == {"ok": True}

        _assert_error_response(client.get("/api/shared", headers=auth_a))
        _assert_error_response(client.get("/api/shared/zip", headers=auth_a))
        assert client.get("/api/shared", headers=auth_b).status_code == 200
        zip_b_after = client.get("/api/shared/zip", headers=auth_b)
        assert zip_b_after.status_code == 200
        assert zip_b_after.headers.get("X-Zip-SHA256") == d_b["sha256"]

        deliveries_after = {d["id"]: d for d in client.get("/api/state").json()["deliveries"]}
        assert deliveries_after[d_a["id"]]["shared"] is False
        assert deliveries_after[d_b["id"]]["shared"] is True

        # Re-sharing d_a rotates token; old revoked token must stay rejected.
        tok_a2 = client.post(f"/api/deliveries/{d_a['id']}/share", headers=HEADERS).json()["token"]
        assert tok_a2 and tok_a2 != tok_a
        _assert_error_response(client.get("/api/shared", headers=auth_a))
        _assert_error_response(client.get("/api/shared/zip", headers=auth_a))
        meta_a2 = client.get("/api/shared", headers={"Authorization": f"Bearer {tok_a2}"})
        assert meta_a2.status_code == 200 and meta_a2.json()["id"] == d_a["id"]


def test_stale_rev_and_missing_csrf_header_reject_writes(tmp_path: Path) -> None:
    """Stale/future rev and missing/wrong X-JJRY header must reject all write operations without mutating state."""
    with TestClient(create_app(tmp_path, testing=True)) as client:
        t0 = client.post("/api/sample", headers=HEADERS).json()
        tid = t0["id"]
        rev0 = t0["rev"]
        item0_id = t0["items"][0]["id"]

        # Advance rev0 -> rev1 via valid edit.
        cfg1 = copy.deepcopy(t0["config"])
        cfg1["B"]["take"] = 1
        t1 = client.post(
            f"/api/tasks/{tid}/edit",
            headers=HEADERS,
            json={"rev": rev0, "config": cfg1},
        ).json()
        rev1 = t1["rev"]
        assert rev1 > rev0

        snap_task = client.get(f"/api/tasks/{tid}").json()
        snap_state = client.get("/api/state").json()

        # Stale rev0 must fail on EVERY task write action.
        stale_cfg = copy.deepcopy(cfg1)
        stale_cfg["B"]["take"] = 2
        stale_calls = [
            (f"/api/tasks/{tid}/edit", {"rev": rev0, "config": stale_cfg}),
            (f"/api/tasks/{tid}/star", {"rev": rev0, "item_id": item0_id}),
            (f"/api/tasks/{tid}/ask", {"rev": rev0, "text": "只要1张", "model": False, "samples": False}),
            (f"/api/tasks/{tid}/freeze", {"rev": rev0, "lane": "A", "media": False}),
            (f"/api/tasks/{tid}/annotate", {"rev": rev0, "ids": [item0_id]}),
            (f"/api/tasks/{tid}/reset", {"rev": rev0, "item_id": item0_id}),
            # Future bogus rev must also fail.
            (f"/api/tasks/{tid}/edit", {"rev": rev1 + 99, "config": stale_cfg}),
            (f"/api/tasks/{tid}/freeze", {"rev": rev1 + 99, "lane": "A", "media": False}),
        ]
        for path, payload in stale_calls:
            _assert_error_response(client.post(path, headers=HEADERS, json=payload))

        # Valid rev1 without X-JJRY: 1 (or wrong value) must also fail.
        for bad_headers in ({}, {"X-JJRY": "0"}, {"X-JJRY": "true"}):
            _assert_error_response(
                client.post(f"/api/tasks/{tid}/edit", headers=bad_headers, json={"rev": rev1, "config": stale_cfg})
            )
            _assert_error_response(
                client.post(f"/api/tasks/{tid}/star", headers=bad_headers, json={"rev": rev1, "item_id": item0_id})
            )
            _assert_error_response(
                client.post(
                    f"/api/tasks/{tid}/freeze",
                    headers=bad_headers,
                    json={"rev": rev1, "lane": "A", "media": False},
                )
            )

        assert client.get(f"/api/tasks/{tid}").json() == snap_task
        assert client.get("/api/state").json() == snap_state
        assert snap_state["calls"]["vision"] == 0
        assert snap_state["calls"]["plans"] == 0


def test_local_pair_originals_and_tamper_mismatch_counterexamples(tmp_path: Path) -> None:
    """Original verification is local-only for train.jsonl, rejects tamper/swap/missing files, and performs no writes."""
    files, originals = _three_image_sidecar_fixture()
    with TestClient(create_app(tmp_path, testing=True)) as client:
        task = client.post("/api/import", headers=HEADERS, files=files, data={"name": "本机原件核对"}).json()
        delivery = client.post(
            f"/api/tasks/{task['id']}/freeze",
            headers=HEADERS,
            json={"rev": task["rev"], "lane": "A", "media": False},
        ).json()
        assert delivery["ready"] == 2  # boat.png & bowl.png ready; bouquet.png excluded.

        state_before = client.get("/api/state").json()
        task_before = client.get(f"/api/tasks/{task['id']}").json()

        boat_bytes = originals["boat.png"]
        bowl_bytes = originals["bowl.png"]
        tampered_boat = _make_png(24, 18, (1, 2, 3))
        assert _sha256(tampered_boat) != _sha256(boat_bytes)

        # Counterexample 1: tampered original bytes under authentic filename.
        _assert_error_response(
            client.post(
                f"/api/deliveries/{delivery['id']}/pair",
                headers=HEADERS,
                files=[
                    ("files", ("boat.png", tampered_boat, "image/png")),
                    ("files", ("bowl.png", bowl_bytes, "image/png")),
                ],
            )
        )

        # Counterexample 2: swapped filenames vs original hashes.
        _assert_error_response(
            client.post(
                f"/api/deliveries/{delivery['id']}/pair",
                headers=HEADERS,
                files=[
                    ("files", ("boat.png", bowl_bytes, "image/png")),
                    ("files", ("bowl.png", boat_bytes, "image/png")),
                ],
            )
        )

        # Counterexample 3: incomplete originals (missing one ready file).
        _assert_error_response(
            client.post(
                f"/api/deliveries/{delivery['id']}/pair",
                headers=HEADERS,
                files=[("files", ("boat.png", boat_bytes, "image/png"))],
            )
        )

        # Counterexample 4: missing X-JJRY: 1 header.
        _assert_error_response(
            client.post(
                f"/api/deliveries/{delivery['id']}/pair",
                files=[
                    ("files", ("boat.png", boat_bytes, "image/png")),
                    ("files", ("bowl.png", bowl_bytes, "image/png")),
                ],
            )
        )

        # Positive case: exact matched local originals produce UTF-8 train.jsonl without DB mutations.
        r_ok = client.post(
            f"/api/deliveries/{delivery['id']}/pair",
            headers=HEADERS,
            files=[
                ("files", ("boat.png", boat_bytes, "image/png")),
                ("files", ("bowl.png", bowl_bytes, "image/png")),
            ],
        )
        assert r_ok.status_code == 200, r_ok.text
        records = [json.loads(line) for line in r_ok.content.decode("utf-8").splitlines() if line.strip()]
        assert len(records) == 2

        by_id = {it["id"]: it["name"] for it in task["items"]}
        expected_texts = {
            by_id[row["id"]]: row["text"]
            for row in task["results"]["A"]["rows"]
            if row["status"] == "ready"
        }
        seen_images: set[str] = set()
        for rec in records:
            for key in ("image", "sha256", "text", "format"):
                assert key in rec, f"Missing train.jsonl field: {key}"
            img_name = rec["image"]
            assert "/" not in img_name and "\\" not in img_name
            assert img_name in expected_texts
            assert rec["sha256"] == _sha256(originals[img_name])
            assert rec["text"] == expected_texts[img_name]
            seen_images.add(img_name)

        assert seen_images == {"boat.png", "bowl.png"}
        assert "bouquet.png" not in seen_images
        assert client.get("/api/state").json() == state_before
        assert client.get(f"/api/tasks/{task['id']}").json() == task_before


def test_manifest_grouping_dedupe_selection_unknown_state_and_offline_ask(tmp_path: Path) -> None:
    """Validates manifest.jsonl import, duplicate-SHA id stability, grouping/dedupe/selection, offline ask, and unknown-state safety."""
    dup_png = _make_png(16, 16, (100, 110, 120))
    p2_png = _make_png(16, 16, (130, 140, 150))
    nogrp_png = _make_png(16, 16, (160, 170, 180))

    manifest_lines = [
        {
            "file": "dup1.png",
            "post_id": "p1",
            "author_id": "u1",
            "annotations": [
                {"kind": "entity", "text": "纸船", "vertex": "v1", "bbox": None, "links": []},
                {"kind": "image", "text": "纸船图1", "vertex": "", "bbox": None, "links": []},
            ],
        },
        {
            "file": "dup2.png",
            "post_id": "p1",
            "author_id": "u1",
            "annotations": [
                {"kind": "entity", "text": "纸船", "vertex": "v1", "bbox": None, "links": []},
                {"kind": "image", "text": "纸船图2", "vertex": "", "bbox": None, "links": []},
            ],
        },
        {
            "file": "p2.png",
            "post_id": "p2",
            "author_id": "u2",
            "annotations": [
                {"kind": "entity", "text": "茶碗", "vertex": "v1", "bbox": None, "links": []},
                {"kind": "image", "text": "茶碗图", "vertex": "", "bbox": None, "links": []},
            ],
        },
        {
            "file": "nogrp.png",
            "annotations": [
                {"kind": "entity", "text": "花束", "vertex": "v1", "bbox": None, "links": []},
                {"kind": "image", "text": "花束图", "vertex": "", "bbox": None, "links": []},
            ],
        },
    ]
    manifest_bytes = "\n".join(json.dumps(row, ensure_ascii=False) for row in manifest_lines).encode("utf-8")

    with TestClient(create_app(tmp_path, testing=True)) as client:
        # Invalid imports must fail cleanly.
        _assert_error_response(
            client.post(
                "/api/import",
                headers=HEADERS,
                files=[("files", ("broken.png", b"not-a-valid-image", "image/png"))],
            )
        )
        _assert_error_response(
            client.post(
                "/api/import",
                headers=HEADERS,
                files=[("files", ("only_meta.json", b'{"caption": "orphan"}', "application/json"))],
            )
        )

        r_imp = client.post(
            "/api/import",
            headers=HEADERS,
            files=[
                ("files", ("dup1.png", dup_png, "image/png")),
                ("files", ("dup2.png", dup_png, "image/png")),
                ("files", ("p2.png", p2_png, "image/png")),
                ("files", ("nogrp.png", nogrp_png, "image/png")),
                ("files", ("manifest.jsonl", manifest_bytes, "application/json")),
            ],
            data={"name": "清单分组去重"},
        )
        assert r_imp.status_code == 200, r_imp.text
        t0 = r_imp.json()
        _assert_task_shape(t0)
        assert len(t0["items"]) == 4

        by_name = {it["name"]: it for it in t0["items"]}
        assert by_name["dup1.png"]["sha"] == by_name["dup2.png"]["sha"]
        assert by_name["dup1.png"]["id"] != by_name["dup2.png"]["id"]
        assert by_name["nogrp.png"]["post_id"] == ""
        b_hash_init = _lane_hash(t0["results"]["B"])

        # Dedupe by SHA on Lane A only; Lane B must stay unchanged.
        cfg_dedupe = copy.deepcopy(t0["config"])
        cfg_dedupe["A"]["dedupe"] = True
        t1 = client.post(
            f"/api/tasks/{t0['id']}/edit",
            headers=HEADERS,
            json={"rev": t0["rev"], "config": cfg_dedupe},
        ).json()
        assert t1["results"]["A"]["total"] == 4
        assert t1["results"]["A"]["ready"] == 3
        assert _lane_hash(t1["results"]["B"]) == b_hash_init

        # Group by post_id (per_group=1) on Lane A: caps p1 to 1 and rejects missing post_id.
        cfg_group = copy.deepcopy(t1["config"])
        cfg_group["A"]["dedupe"] = False
        cfg_group["A"]["group"] = "post_id"
        cfg_group["A"]["per_group"] = 1
        t2 = client.post(
            f"/api/tasks/{t0['id']}/edit",
            headers=HEADERS,
            json={"rev": t1["rev"], "config": cfg_group},
        ).json()
        assert t2["results"]["A"]["total"] == 4
        assert t2["results"]["A"]["ready"] == 2
        a_rows_by_id = {row["id"]: row for row in t2["results"]["A"]["rows"]}
        assert a_rows_by_id[by_name["nogrp.png"]["id"]]["status"] != "ready"
        assert a_rows_by_id[by_name["nogrp.png"]["id"]]["reason"].strip()
        assert _lane_hash(t2["results"]["B"]) == b_hash_init

        # Selection boundaries: [] -> 0 rows; [single_id] -> only that item.
        cfg_empty = copy.deepcopy(t2["config"])
        cfg_empty["selection"] = []
        t3 = client.post(
            f"/api/tasks/{t0['id']}/edit",
            headers=HEADERS,
            json={"rev": t2["rev"], "config": cfg_empty},
        ).json()
        assert t3["results"]["A"]["total"] == 0 and t3["results"]["A"]["rows"] == []
        assert t3["results"]["B"]["total"] == 0 and t3["results"]["B"]["rows"] == []

        only_id = by_name["p2.png"]["id"]
        cfg_one = copy.deepcopy(t3["config"])
        cfg_one["selection"] = [only_id]
        t4 = client.post(
            f"/api/tasks/{t0['id']}/edit",
            headers=HEADERS,
            json={"rev": t3["rev"], "config": cfg_one},
        ).json()
        assert [row["id"] for row in t4["results"]["A"]["rows"]] == [only_id]
        assert [row["id"] for row in t4["results"]["B"]["rows"]] == [only_id]

        # Offline ask (model=False) works with local rules and zero external model calls.
        prev_msgs = len(t4["messages"])
        r_ask = client.post(
            f"/api/tasks/{t0['id']}/ask",
            headers=HEADERS,
            json={"rev": t4["rev"], "text": "只保留1张并去掉水印", "model": False, "samples": False},
        )
        assert r_ask.status_code == 200, r_ask.text
        t5 = r_ask.json()
        _assert_task_shape(t5)
        assert len(t5["messages"]) >= prev_msgs + 2
        assert any(m["role"] == "assistant" and m["text"].strip() for m in t5["messages"][prev_msgs:])
        calls = client.get("/api/state").json()["calls"]
        assert calls["vision"] == 0
        assert calls["plans"] == 0

    # Pure flow contract check: an item in unknown receipt state with no annotations must never pass as ready.
    unknown_item = {
        "id": "unknown-1",
        "name": "pending.png",
        "sha": "0" * 64,
        "width": 16,
        "height": 16,
        "post_id": "p1",
        "author_id": "u1",
        "annotations": [],
        "state": "unknown",
        "error": "回执不明，待核销",
        "starred": False,
    }
    flow_res = run_flow([unknown_item], Config())
    for lane in ("A", "B"):
        assert flow_res[lane]["ready"] == 0
        row = flow_res[lane]["rows"][0]
        assert row["status"] != "ready"
        assert row["rank"] is None
        assert row["reason"].strip()
