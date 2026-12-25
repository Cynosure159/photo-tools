from collections import Counter
from dataclasses import replace
from datetime import timedelta

from src.infrastructure import photo_time
from src.infrastructure.jpeg import TAGS
from src.infrastructure.scan import files, identity
from src.models.batch import Plan, State
from src.models.time_shift import NAMES, Change, TimeRow, TimeShiftRequest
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
    if not fields or not offset:
        raise ValueError("请勾选字段并设置非零偏移")
    return TimeShiftRequest(
        tuple(dict.fromkeys(selected_files)),
        selected_directory,
        offset,
        fields,
        output,
        fill,
    )


def change(t, key, req, path):
    before = getattr(t, key + "_at")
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


def generate_preview(request, progress=None, cache=None):
    cache = cache or {}
    progress = progress or Progress()
    paths = (
        tuple(cache)
        or request.paths
        or tuple(
            p
            for p in files(request.directory, progress)
            if photo_time.is_supported_photo(p)
        )
    )
    names = Counter(p.name.casefold() for p in paths)
    records = []
    for i, path in enumerate(paths, 1):
        progress.scan(i, path)
        target = request.output / path.name if request.output else None
        try:
            if target and (target.exists() or names[path.name.casefold()] > 1):
                raise ValueError("副本重名，跳过")
            if path in cache and cache[path].timestamps:
                t, stamp = cache[path].timestamps, cache[path].stamp
            else:
                stamp = identity(path)
                t = photo_time.read_photo_timestamps(
                    path, exif=bool(TAGS.keys() & set(request.fields))
                )
            changes = tuple(change(t, key, request, path) for key in request.fields)
            ready = any(c.state == State.READY for c in changes)
            row = TimeRow(
                path=path,
                target=target,
                changes=changes,
                timestamps=t,
                stamp=stamp,
                state=State.READY if ready else State.SKIP,
                message=" · ".join(c.reason for c in changes if c.reason),
            )
        except (OSError, OverflowError, ValueError) as exc:
            row = TimeRow(path=path, target=target, state=State.SKIP, message=str(exc))
        records.append(row)
    return Plan(request=request, records=tuple(records))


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
            replace(c, state=State.READY, reason="")
            for c in row.changes
            if c.state in (State.FAILED, State.READY)
        )
        if todo:
            records.append(replace(row, state=State.READY, changes=todo, message=""))
    return replace(plan, records=tuple(records), finished=False)
