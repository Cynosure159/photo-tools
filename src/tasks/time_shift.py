from dataclasses import replace
from datetime import datetime, timedelta

from src.infrastructure import photo_time
from src.infrastructure.formats import CAMERA, FORMATS, is_supported_photo
from src.infrastructure.jpeg import TAGS
from src.infrastructure.scan import files, identity
from src.models.batch import State
from src.models.time_shift import NAMES, Change, TimePlan, TimeRow, TimeShiftRequest
from src.services.batch import Progress, execute


def build_time_shift_request(
    *,
    selected_files,
    selected_directory,
    offset_days,
    offset_hours,
    offset_minutes,
    offset_seconds,
    update_created_at,
    update_modified_at,
    update_taken_at,
    extra=(),
    output=None,
    fill="",
    reference=None,
    correct=None,
    body="",
    follow=False,
):
    offset = timedelta(
        days=offset_days,
        hours=offset_hours,
        minutes=offset_minutes,
        seconds=offset_seconds,
    )
    fields = (
        tuple(
            k
            for k, v in (
                ("taken", update_taken_at),
                ("modified", update_modified_at),
                ("created", update_created_at),
            )
            if v
        )
        + extra
    )
    if not fields or (
        not offset and not reference and not (follow and fields == ("modified",))
    ):
        raise ValueError("请勾选字段并设置非零偏移")
    return TimeShiftRequest(
        tuple(dict.fromkeys(selected_files)),
        selected_directory,
        offset,
        fields,
        output,
        fill,
        reference,
        correct,
        body,
        follow,
    )


def change(t, key, req, path):
    item = compute_change(t, key, req, path)
    if item.after and key in ("modified", "created"):
        local = datetime.fromtimestamp(item.after.timestamp())
        if abs(local - item.after) > timedelta(microseconds=1):
            return Change(key, item.before, None, State.SKIP, "目标本地时间不存在")
    return item


def compute_change(t, key, req, path):
    before = getattr(t, key + "_at")
    if key == "modified" and req.follow:
        if not t.taken_at:
            return Change(key, before, None, State.SKIP, "缺少拍摄时间，待核对")
        after = t.taken_at
        if "taken" in req.fields and photo_time.supports_taken_time_write(path):
            after += req.offset
        return Change(key, before, after, reason="跟随拍摄时间", follow=True)
    source = before
    reason = ""
    if key == "taken" and before is None and req.fill and not t.error:
        source = getattr(t, req.fill + "_at")
        reason = "补自" + NAMES[req.fill]
    if key in TAGS and not photo_time.supports_taken_time_write(path):
        reason = "此格式 EXIF 只读"
    elif key == "created" and not photo_time.supports_created_time_write():
        reason = "本平台创建时间只读"
    elif source is None:
        reason = t.error or "缺少" + NAMES[key]
    else:
        after = source + req.offset
        if key in TAGS:
            after = after.replace(microsecond=0)
        return Change(key, before, after, reason=reason)
    return Change(key, before, None, State.SKIP, reason)


def generate_preview(
    request, progress=None, cache: TimePlan | None = None, kept=frozenset()
):
    previous = {r.path: r for r in cache.records} if cache else {}
    progress = progress or Progress()
    paths = (
        tuple(previous)
        or request.paths
        or tuple(p for p in files(request.directory, progress) if is_supported_photo(p))
    )
    need_exif = bool(
        TAGS.keys() & set(request.fields)
        or request.body
        or request.follow
        or request.reference
    )
    # ExifTool 分批读取。先固定每张相机文件的身份，避免套用同路径旧读数。
    stamps = {}
    if need_exif:
        for i, path in enumerate(paths, 1):
            if path in previous or FORMATS.get(path.suffix.lower()) != CAMERA:
                continue
            progress.scan(i, path)
            try:
                stamps[path] = identity(path)
            except OSError:
                stamps[path] = None
        if request.reference and request.reference not in stamps:
            stamps[request.reference] = identity(request.reference)
    external = photo_time.camera_metadata(stamps, progress) if stamps else {}
    reference_stamp = ()
    if request.reference:
        reference_stamp = identity(request.reference)
        if reference_stamp != stamps[request.reference] or (
            cache and cache.reference_stamp != reference_stamp
        ):
            raise ValueError("参照照片已变化，请重新读盘")
        ref = photo_time.read_photo_timestamps(
            request.reference, external=external.get(request.reference)
        )
        if not ref.taken_at:
            raise ValueError("参照照片缺少拍摄时间")
        offset = request.correct - ref.taken_at
        if not offset and not request.follow:
            raise ValueError("参照偏移为零")
        if request.body == "@reference" and not ref.camera:
            raise ValueError("参照照片缺少机身信息，请指定文件组")
        request = replace(
            request,
            offset=offset,
            body=ref.camera if request.body == "@reference" else request.body,
        )
    records = []
    for i, path in enumerate(paths, 1):
        progress.scan(i, path)
        target = request.output / path.name if request.output else None
        try:
            if path in previous:
                saved = previous[path]
                if saved.timestamps is None:
                    records.append(saved)
                    continue
                t, stamp = saved.timestamps, saved.stamp
            else:
                stamp = identity(path)
                if path in stamps and stamp != stamps[path]:
                    records.append(
                        TimeRow(
                            path=path,
                            state=State.REVIEW,
                            message="照片已变化，请重新读盘",
                        )
                    )
                    continue
                t = photo_time.read_photo_timestamps(
                    path, exif=need_exif, external=external.get(path)
                )
            if target and target.exists():
                raise ValueError("副本已存在")
            if request.body and request.body != t.camera:
                records.append(
                    TimeRow(
                        path=path,
                        timestamps=t,
                        stamp=stamp,
                        state=State.KEEP,
                        message="不属于指定机身",
                    )
                )
                continue
            changes = tuple(change(t, key, request, path) for key in request.fields)
            ready = any(c.state == State.READY for c in changes)
            row = TimeRow(
                path=path,
                target=target,
                changes=changes,
                timestamps=t,
                stamp=stamp,
                state=State.READY
                if ready
                else State.REVIEW
                if request.follow and not t.taken_at
                else State.SKIP,
                message=" · ".join(c.reason for c in changes if c.reason),
            )
        except (OSError, OverflowError, ValueError) as exc:
            row = TimeRow(path=path, target=target, state=State.SKIP, message=str(exc))
        records.append(row)
    plan = TimePlan(
        request=request, records=tuple(records), reference_stamp=reference_stamp
    )
    return plan.select(kept, False)


def apply_changes(row):
    path = row.target or row.path
    if row.stamp and identity(path if row.copied else row.path) != row.stamp:
        return replace(row, state=State.REVIEW, message="照片已更换，请刷新")
    changes = {
        c.field: c.after
        for c in row.changes
        if c.field in TAGS and c.state == State.READY
    }
    copied = row.copied
    error = ""
    if changes or (row.target and not copied):
        try:
            photo_time.write_photo(path if copied else row.path, path, changes)
            copied = bool(row.target)
        except Exception as exc:
            error = str(exc)
    results = []
    for c in row.changes:
        if c.state != State.READY:
            results.append(c)
            continue
        try:
            if error and (c.field in TAGS or (row.target and not copied)):
                raise OSError(error)
            if c.field == "modified" and c.follow and error and "taken" in changes:
                raise OSError("拍摄时间写入失败")
            if c.field == "modified":
                photo_time.set_modified_time(path, c.after)
            if c.field == "created":
                photo_time.set_created_time(path, c.after)
            results.append(replace(c, state=State.OK))
        except Exception as exc:
            results.append(
                replace(c, state=State.FAILED, reason=f"{NAMES[c.field]}失败：{exc}")
            )
    states = {c.state for c in results}
    state = (
        State.FAILED
        if State.OK not in states
        else State.OK
        if len(states) == 1
        else State.PARTIAL
    )
    return replace(
        row,
        copied=copied,
        stamp=identity(path if copied else row.path),
        changes=tuple(results),
        state=state,
        message=" · ".join(c.reason for c in results if c.reason),
    )


def execute_time_shift(plan, progress=None):
    return execute(plan, apply_changes, progress)


def retry_time(plan):
    records = []
    for row in plan.records:
        if row.state not in (State.FAILED, State.PENDING, State.PARTIAL):
            continue
        todo = tuple(
            replace(
                c,
                state=State.READY,
                reason="跟随拍摄时间"
                if plan.request.follow and c.field == "modified"
                else "",
            )
            for c in row.changes
            if c.state in (State.FAILED, State.READY)
        )
        if todo:
            records.append(replace(row, state=State.READY, changes=todo, message=""))
    remaining = tuple(dict.fromkeys(c.field for row in records for c in row.changes))
    return replace(
        plan,
        request=replace(plan.request, fields=remaining),
        records=tuple(records),
        finished=False,
        notice="仅按原目标重试，重新预览将开始新批次",
    )
