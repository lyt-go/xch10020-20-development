"""返标交接单领域服务：把一组到期设备批量安排返标，并登记候补设备。

规则：
- 只接受本工地设备台账里实际登记、且未停用（不合格）的设备；
- 一张交接单同一批次只生效一次：同一设备已有未收工的交接单、或本批内重复出现，
  直接拒绝，不能产生两张生效交接单；
- 返标时段与已预约该设备的原位测试占用冲突时，先安排不冲突的设备，
  冲突设备提示“下一批再送”，并把可用候补设备带回来供改约；
- 交接单一旦生效，交接中的设备不能再被原位测试开测受领。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.services import equipment_registry as registry
from app.services.base import BaseModuleService
from app.services.errors import DomainError
from app.store import store


class ReturnBatchService(BaseModuleService):
    MODULE = registry.HANDOVER_MODULE
    ENTITY = "返标交接单"
    OPERATION_TERM = "确认交接"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "交接单号", "返标批次", "仪器编号", "设备清单", "候补设备",
        "返标日期", "返标时段", "交接状态", "经办人", "备注说明",
    ]
    REQUIRED_FIELDS = ["交接单号", "返标批次", "仪器编号"]
    STATUS_ORDER = ["待返标", "已交接", "已收工", "已作废"]
    ACTION_RULES = {
        "确认交接": "已交接",
        "确认收工": "已收工",
        "作废交接": "已作废",
        "安排下一批": "待返标",
    }
    NEGATIVE_ACTIONS = ["作废交接"]

    def transaction_modules(self) -> list[str]:
        return [registry.EQUIPMENT_MODULE, registry.TEST_MODULE]

    # ---- 查询：谁受领、能不能用、哪些下一批再送 --------------------------------

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return {**entry, **self.explain(entry)}

    def explain(self, entry: dict[str, Any]) -> dict[str, Any]:
        """交接单的现场核对视图：谁实际受领、候补是否可用、下一批再送什么。"""
        numbers = list(entry.get("设备编号清单") or registry.handover_devices(entry))
        handover_parts = [
            self._device_line(no) for no in numbers
        ]
        batch = entry.get("候补批次") or []
        deferred = list(entry.get("下一批再送") or [])
        return {
            "设备核对": handover_parts,
            "候补核对": [self._device_line(no, substitute=True) for no in batch],
            "下一批再送设备": deferred,
            "实际受领": [
                claim
                for no in numbers
                for claim in (registry.claim_summary(row) for row in registry.active_claims(no))
            ],
        }

    @staticmethod
    def _device_line(no: str, *, substitute: bool = False) -> dict[str, Any]:
        row = registry.find_equipment(no)
        # 候补只要求“现在能顶班”，不需要能返标；返标设备反过来要按返标口径判断。
        blockers = registry.device_blockers(row, for_return=not substitute)
        return {
            "仪器编号": no,
            "仪器名称": (row or {}).get("仪器名称"),
            "标定状态": (row or {}).get("status"),
            "已登记": row is not None,
            "可用": not blockers,
            "说明": "可用" if not blockers else "；".join(blockers),
        }

    def availability(self, no: str) -> dict[str, Any]:
        """设备当前能不能被测试使用，以及预计占用时段、候补设备。"""
        return registry.availability(no)

    def candidates(self, site: str | None = None) -> list[dict[str, Any]]:
        return registry.qualified_substitutes(site or registry.DEFAULT_SITE)

    # ---- 批量提交 --------------------------------------------------------------

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.transaction([self.MODULE, *self.transaction_modules()]):
            try:
                return self._dispatch_batch(values)
            except DomainError as error:
                return None, [error.message]

    def _dispatch_batch(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        site = registry.normalize_site(values.get("所属工地"))
        numbers = self._requested_numbers(values)
        if not numbers:
            return None, ["设备清单"]
        if not str(values.get("返标日期") or "").strip():
            return None, ["返标日期"]
        window_start, window_end = self._window(values)
        batch_no = registry.next_batch_no(store.rows(self.MODULE))
        accepted: list[str] = []
        rejected: list[dict[str, str]] = []
        deferred: list[str] = []

        for no in numbers:
            row = registry.find_equipment(no)
            if row is None or registry.row_site(row) != site:
                rejected.append({"仪器编号": no, "原因": "未在本工地实际登记，不能进返标单"})
                continue
            if row.get("status") == "不合格":
                rejected.append({"仪器编号": no, "原因": "设备已停用，不能返标，也不能当候补"})
                continue
            if registry.handovers_for(no):
                rejected.append({"仪器编号": no, "原因": "设备已有生效中的返标交接单，禁止重复提交"})
                continue
            conflict = self._conflict(no, window_start, window_end)
            if conflict:
                deferred.append(no)
                rejected.append({"仪器编号": no, "原因": conflict})
                continue
            accepted.append(no)

        if not accepted:
            # 整批都被规则拒绝时用 DomainError 把原因带出去，而不是伪装成“缺字段”。
            raise DomainError(
                "；".join(f"{item['仪器编号']}：{item['原因']}" for item in rejected)
                or "设备清单中没有可返标的设备"
            )

        # 候补只从台账里同工地、未停用、标定有效、且不在返标/受领中的设备里挑。
        # 候补与返标设备使用同一张台账快照，避免拿已停用的 E-14 或正在返标的设备顶班。
        substitutes = registry.substitute_numbers(
            site, exclude=numbers, start=window_start, end=window_end)
        next_batch = self._next_batch_plan(
            deferred, accepted, rejected, site, window_start, window_end)

        existing = store.rows(self.MODULE)
        handover = {
            "id": max((int(row.get("id", 0)) for row in existing), default=0) + 1,
            "status": "待返标",
            "pending": True,
            "abnormal": bool(deferred),
            "交接单号": self._next_handover_no(),
            "返标批次": batch_no,
            "仪器编号": "、".join(accepted),
            "设备清单": "、".join(accepted),
            "设备编号清单": accepted,
            "候补设备": "、".join(substitutes),
            "候补批次": substitutes,
            "返标日期": str(values.get("返标日期")).strip(),
            "返标时段": str(values.get("返标时段") or "下午").strip() or "下午",
            "交接状态": "待返标",
            "经办人": str(values.get("经办人") or "").strip(),
            "所属工地": site,
            "下一批再送": deferred,
            "下一批安排": next_batch,
            "提交说明": self._summary(accepted, deferred, rejected, substitutes),
            "备注说明": str(values.get("备注说明") or "").strip(),
        }
        existing.append(handover)
        return handover, []

    def _next_batch_plan(
        self,
        deferred: list[str],
        accepted: list[str],
        rejected: list[dict[str, str]],
        site: str,
        start: datetime | None,
        end: datetime | None,
    ) -> list[dict[str, Any]]:
        """给“下一批再送”的设备排一个具体的下一批时段。

        当前批次是下午就排次日上午，其它情况顺延一天；只排序，不落库，
        真正生成交接单由“安排下一批”动作完成，避免一次提交产生多张生效单。
        """
        if not deferred:
            return []
        reasons = {item["仪器编号"]: item["原因"] for item in rejected}
        day = start.date() if start else date.today()
        afternoon = bool(start and start.hour >= 12)
        next_day = day.fromordinal(day.toordinal() + 1)
        next_start = datetime.combine(next_day, datetime.min.time()).replace(
            hour=8 if afternoon else 13)
        next_end = next_start.replace(hour=12 if afternoon else 18)
        plan = []
        for no in deferred:
            candidate = registry.qualified_substitutes(
                site, exclude=[no, *deferred, *accepted],
                start=next_start, end=next_end)
            plan.append({
                "仪器编号": no,
                "原因": reasons.get(no, ""),
                "建议返标开始": next_start.isoformat(sep=" "),
                "建议返标结束": next_end.isoformat(sep=" "),
                "可用候补": [registry.equipment_no(row) for row in candidate],
            })
        return plan

    def _requested_numbers(self, values: dict[str, Any]) -> list[str]:
        raw: list[str] = []
        for key in ("设备清单", "仪器编号", "设备编号清单"):
            value = values.get(key)
            if isinstance(value, (list, tuple)):
                raw.extend(str(item) for item in value)
            elif value:
                raw.extend(str(value).split("、") if "、" in str(value) else [str(value)])
        seen: list[str] = []
        for item in raw:
            for part in str(item).replace(",", "、").replace("，", "、").split("、"):
                part = part.strip(registry.STRIP_CHARS)
                if part and part not in seen:
                    seen.append(part)
        return seen

    @staticmethod
    def _window(values: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
        day = str(values.get("返标日期") or "").strip()
        period = str(values.get("返标时段") or "").strip()
        start_text = str(values.get("返标开始") or "").strip()
        end_text = str(values.get("返标结束") or "").strip()
        if start_text:
            return registry.parse_datetime(start_text), registry.parse_datetime(end_text, end_of_day=True)
        if "上午" in period:
            return (
                registry.parse_datetime(f"{day} 08:00"),
                registry.parse_datetime(f"{day} 12:00"),
            )
        if "下午" in period:
            return (
                registry.parse_datetime(f"{day} 13:00"),
                registry.parse_datetime(f"{day} 18:00"),
            )
        return (
            registry.parse_datetime(day),
            registry.parse_datetime(day, end_of_day=True),
        )

    def _conflict(self, no: str, start: datetime | None, end: datetime | None) -> str | None:
        for test in registry.occupying_tests(no):
            booked_start, booked_end = registry.booking_window(test)
            if registry.windows_overlap(start, end, booked_start, booked_end):
                holder = test.get("受领人") or test.get("操作人") or "未登记"
                return (
                    f"返标时段与测试 {test.get('测试编号')} 的占用"
                    f"（{test.get('预计占用开始') or '未填'} ~ {test.get('预计占用结束') or '未填'}，"
                    f"状态 {test.get('status')}，受领人 {holder}）冲突，需安排到下一批"
                )
        return None

    def _next_handover_no(self) -> str:
        count = len(store.rows(self.MODULE)) + 1
        return f"HAND-{date.today():%Y%m%d}-{count:03d}"

    @staticmethod
    def _summary(
        accepted: list[str],
        deferred: list[str],
        rejected: list[dict[str, str]],
        substitutes: list[str],
    ) -> str:
        parts = [f"本批返标：{'、'.join(accepted) or '无'}"]
        parts.append(f"下一批再送：{'、'.join(deferred) or '无'}")
        if rejected:
            parts.append("拒绝：" + "；".join(f"{r['仪器编号']}（{r['原因']}）" for r in rejected))
        parts.append(f"候补设备：{'、'.join(substitutes) or '无'}")
        return "；".join(parts)

    # ---- 交接状态 --------------------------------------------------------------

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "安排下一批":
            return self._rebook(entry, values or {})
        current = entry.get("status")
        if action == "确认交接":
            if current != "待返标":
                return None, f"交接单当前为「{current}」，只有待返标的交接单可以确认交接"
        elif action == "确认收工":
            if current not in ("待返标", "已交接"):
                return None, f"交接单当前为「{current}」，不能确认收工"
        elif action == "作废交接":
            if current in ("已收工", "已作废"):
                return None, f"交接单当前为「{current}」，无需重复作废"
        else:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        entry, message = super()._run_action(entry_id, action, values)
        if entry is not None:
            entry["交接状态"] = entry.get("status")
        return entry, message

    def _rebook(
        self, entry: dict[str, Any], values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        """把“下一批再送”的设备登记为一张新的待返标交接单。"""
        planned = {
            item.get("仪器编号"): item for item in entry.get("下一批安排") or []
        }
        numbers = [
            str(no) for no in (values.get("设备清单") or entry.get("下一批再送") or [])
            if no
        ]
        if not numbers:
            return None, "没有需要安排到下一批的设备"
        first = planned.get(numbers[0]) or {}
        # 用排期时算好的下一批时段，避免直接套用本批的冲突时段。
        window_start = values.get("返标开始") or first.get("建议返标开始") or ""
        window_end = values.get("返标结束") or first.get("建议返标结束") or ""
        start_at = registry.parse_datetime(window_start)
        period = "上午" if start_at and start_at.hour < 12 else "下午"
        result, missing = self._dispatch_batch({
            "设备清单": numbers,
            "返标日期": values.get("返标日期") or str(window_start)[:10] or entry.get("返标日期"),
            "返标时段": values.get("返标时段") or period,
            "返标开始": window_start,
            "返标结束": window_end,
            "所属工地": values.get("所属工地") or entry.get("所属工地"),
            "经办人": values.get("经办人") or entry.get("经办人"),
        })
        if result is None:
            return None, "下一批安排失败：" + "、".join(missing)
        return result, f"已为 {result['设备清单']} 生成下一批交接单 {result['交接单号']}"
