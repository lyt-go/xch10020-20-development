"""返标交接与开测受领的业务回归测试。

运行：
    cd backend
    WORKBENCH_DB=/tmp/workbench-test.sqlite3 .venv/bin/python -m unittest \
        tests.test_return_handover -v

用临时 SQLite 文件隔离数据；每个用例前重置设备台账、返标交接单和原位测试，
把题面里的 E-12/E-13（周三到期）、E-14（过期且停用）、E-15（候补）铺成场景。
"""
from __future__ import annotations

import os
import tempfile
import threading
import unittest

DB = os.path.join(tempfile.mkdtemp(prefix="workbench-test-"), "workbench.sqlite3")
os.environ["WORKBENCH_DB"] = DB

from app.services import equipment_registry as registry  # noqa: E402
from app.services import service_for  # noqa: E402
from app.store import store  # noqa: E402

EQUIPMENT = [
    # id, 编号, 名称, 状态, 有效期
    (1, "E-12", "静力触探仪", "已标定", "2026-12-02"),
    (2, "E-13", "十字板剪切仪", "已标定", "2026-12-02"),
    (3, "E-14", "旁压仪", "不合格", "2026-11-01"),
    (4, "E-15", "标准贯入仪", "已标定", "2026-12-31"),
]


def reset():
    with store.edit("equipment_calib"):
        rows = store.rows("equipment_calib")
        rows.clear()
        for entry_id, no, name, status, expiry in EQUIPMENT:
            rows.append({
                "id": entry_id, "status": status, "pending": False, "abnormal": False,
                "仪器名称": name, "仪器编号": no, "所属工地": "本工地",
                "标定日期": "2026-06-01", "标定结果": "合格", "有效期至": expiry,
                "标定人": "设备管理员", "标定机构": "市计量检测所", "备注说明": "",
            })
    with store.edit("return_handover"):
        store.rows("return_handover").clear()
    with store.edit("in_situ_test"):
        rows = store.rows("in_situ_test")
        rows.clear()
        rows.extend([
            {
                "id": 1, "status": "待测试", "pending": True, "abnormal": False,
                "测试编号": "IN_S-0001", "测试钻孔": "BORE-0001", "测试类型": "静力触探",
                "测试深度": "10.0", "测试结果": "", "操作人": "李工", "测试日期": "2026-12-02",
                "预约设备": "E-12", "预计占用开始": "2026-12-02 13:00",
                "预计占用结束": "2026-12-02 17:00", "备注说明": "",
            },
            {
                "id": 2, "status": "待测试", "pending": True, "abnormal": False,
                "测试编号": "IN_S-0002", "测试钻孔": "BORE-0002", "测试类型": "标准贯入",
                "测试深度": "12.0", "测试结果": "", "操作人": "王工", "测试日期": "2026-12-02",
                "预约设备": "E-12", "预计占用开始": "2026-12-02 08:00",
                "预计占用结束": "2026-12-02 11:00", "备注说明": "",
            },
        ])


class ReturnHandoverTest(unittest.TestCase):
    def setUp(self):
        reset()
        self.handover = service_for("return_handover")
        self.test = service_for("in_situ_test")

    def _submit(self, devices, period="下午", day="2026-12-02"):
        return self.handover.create_entry({
            "设备清单": devices, "返标日期": day, "返标时段": period,
            "经办人": "设备管理员",
        })

    # ---- 设备范围 ----

    def test_only_registered_devices_enter_handover(self):
        # E-13 当天没有占用，可以进本批；E-99 不在台账里，必须被拒。
        entry, missing = self._submit(["E-13", "E-99"])
        self.assertEqual(missing, [])
        self.assertEqual(entry["设备编号清单"], ["E-13"])
        self.assertIn("E-99", entry["提交说明"])
        self.assertIn("未在本工地实际登记", entry["提交说明"])

    def test_stopped_device_rejected_and_never_a_substitute(self):
        entry, missing = self._submit(["E-14"])
        self.assertIsNone(entry)
        self.assertTrue(any("已停用" in item for item in missing))
        substitutes = registry.substitute_numbers("本工地")
        self.assertNotIn("E-14", substitutes)
        self.assertIn("E-15", substitutes)

    def test_disabled_device_not_offered_to_test(self):
        ok, message = self.test.perform_action(
            1, "改约换机", {"实际设备号": "E-14", "受领人": "李工"})
        self.assertIsNone(ok)
        self.assertIn("停用", message)

    # ---- 占用冲突与下一批 ----

    def test_conflict_moves_device_to_next_batch_and_returns_substitute(self):
        entry, missing = self._submit(["E-12", "E-13"])
        self.assertEqual(missing, [])
        self.assertEqual(entry["设备编号清单"], ["E-13"])
        self.assertEqual(entry["下一批再送"], ["E-12"])
        self.assertIn("E-15", entry["候补批次"])
        self.assertIn("下一批再送", entry["提交说明"])
        self.assertTrue(entry["下一批安排"])
        self.assertEqual(entry["下一批安排"][0]["仪器编号"], "E-12")

    def test_received_test_blocks_evening_return(self):
        # 上午的测试先真实受领 E-12（状态变为已测试），下午返标仍要算冲突
        ok, _ = self.test.perform_action(
            2, "开始测试",
            {"实际设备号": "E-12", "受领人": "王工", "受领时间": "2026-12-02T08:05:00"})
        self.assertIsNotNone(ok)
        entry, _ = self._submit(["E-12"])
        self.assertIsNone(entry)

    def test_next_batch_defers_to_morning_and_registers(self):
        first, _ = self._submit(["E-12", "E-13"])
        self.assertEqual(first["下一批再送"], ["E-12"])
        second, message = self.handover.perform_action(first["id"], "安排下一批", {})
        self.assertIsNotNone(second, message)
        self.assertEqual(second["设备编号清单"], ["E-12"])
        self.assertEqual(second["返标日期"], "2026-12-03")
        self.assertEqual(second["返标时段"], "上午")
        self.assertEqual(second["返标批次"], "BATCH-0002")
        self.assertNotEqual(second["交接单号"], first["交接单号"])

    def test_availability_reports_holder_and_slots(self):
        self.test.perform_action(
            2, "开始测试",
            {"实际设备号": "E-12", "受领人": "王工", "受领时间": "2026-12-02T08:05:00"})
        view = self.handover.availability("E-12")
        self.assertFalse(view["可用"])
        self.assertIn("王工", view["不可用原因"][0])
        self.assertEqual(view["实际受领"][0]["受领人"], "王工")
        self.assertEqual(view["预计占用时段"][0]["测试编号"], "IN_S-0001")

    # ---- 重复提交 ----

    def test_duplicate_device_cannot_get_second_active_handover(self):
        first, missing = self._submit(["E-13"])
        self.assertEqual(missing, [])
        second, missing2 = self._submit(["E-13"], day="2026-12-03")
        self.assertIsNone(second)
        self.assertTrue(any("禁止重复提交" in item for item in missing2))
        active = [row for row in store.rows("return_handover")
                  if row["status"] in ("待返标", "已交接")]
        self.assertEqual(len(active), 1)

    def test_same_device_twice_in_one_batch_is_one_handover(self):
        entry, _ = self._submit(["E-13", "E-13"])
        self.assertEqual(entry["设备编号清单"], ["E-13"])
        self.assertEqual(len(store.rows("return_handover")), 1)

    def test_handover_blocks_test_from_claiming_returning_device(self):
        self._submit(["E-13"])
        ok, message = self.test.perform_action(
            1, "开始测试", {"实际设备号": "E-13", "替代设备": "E-13", "受领人": "李工"})
        self.assertIsNone(ok)
        self.assertIn("返标交接单", message)
        row = store.find("in_situ_test", 1)
        self.assertNotIn("实际设备号", row)
        self.assertEqual(row["status"], "待测试")

    # ---- 开测与改约 ----

    def test_start_uses_current_booking_and_snapshots_actual_device(self):
        ok, message = self.test.perform_action(
            1, "开始测试", {"受领人": "李工", "受领时间": "2026-12-02T13:05:00"})
        self.assertIsNotNone(ok, message)
        self.assertEqual(ok["实际设备号"], "E-12")
        self.assertEqual(ok["受领人"], "李工")
        self.assertIn("已标定", ok["设备状态快照"])
        self.assertEqual(ok["status"], "已测试")

    def test_no_qualified_substitute_means_no_actual_device(self):
        # E-12/E-13/E-15 都进返标；E-14 停用。IN_S-0002 的上午预约先受领 E-12，
        # 随后 E-12 被返标单占住、E-13/E-15 也在返标里，现场凑不出合格替代。
        self._submit(["E-12", "E-13", "E-15"], period="下午", day="2026-12-02")
        self.test.perform_action(2, "开始测试", {"实际设备号": "E-12", "受领人": "王工"})
        ok, message = self.test.perform_action(
            1, "开始测试", {"实际设备号": "E-12", "受领人": "李工"})
        self.assertIsNone(ok)
        self.assertIn("没有合格替代", message)
        self.assertNotIn("实际设备号", store.find("in_situ_test", 1))

    def test_rebook_keeps_original_device_for_later_audit(self):
        self.test.perform_action(
            1, "开始测试", {"实际设备号": "E-12", "受领人": "李工"})
        ok, message = self.test.perform_action(
            1, "改约换机", {"实际设备号": "E-15", "受领人": "李工"})
        self.assertIsNotNone(ok, message)
        self.assertEqual(ok["原设备号"], "E-12")
        self.assertEqual(ok["实际设备号"], "E-15")
        self.assertEqual(ok["改约记录"][0]["原设备号"], "E-12")
        self.assertEqual(ok["改约记录"][0]["新设备号"], "E-15")
        # 改约后 E-12 不再是本测试的受领设备
        self.assertEqual(registry.active_claims("E-12"), [])

    def test_cannot_receive_device_already_held_by_another_test(self):
        self.test.perform_action(
            2, "开始测试", {"实际设备号": "E-12", "受领人": "王工"})
        ok, message = self.test.perform_action(
            1, "开始测试", {"实际设备号": "E-12", "受领人": "李工"})
        self.assertIsNone(ok)
        self.assertIn("受领", message)

    # ---- 并发 ----

    def test_concurrent_admin_and_tester_do_not_double_book(self):
        results: dict[str, object] = {}

        def admin():
            results["admin"] = self._submit(["E-12", "E-13"])

        def tester():
            results["tester"] = self.test.perform_action(
                2, "开始测试", {"实际设备号": "E-12", "受领人": "王工"})

        threads = [threading.Thread(target=admin), threading.Thread(target=tester)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        handovers = store.rows("return_handover")
        claims = registry.active_claims("E-12")
        for handover in handovers:
            for no in handover["设备编号清单"]:
                # 生效交接单里的设备绝不会同时被测试受领
                self.assertFalse(
                    [claim for claim in claims if claim.get("实际设备号") == no],
                    f"{no} 同时出现在返标单和受领记录中",
                )
        self.assertLessEqual(len(handovers), 1)


if __name__ == "__main__":
    unittest.main()
