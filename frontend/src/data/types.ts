/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean | string[]
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 登记时的多选字段：设备清单这类一次要勾一组设备的场景。 */
  multiFields?: string[]
  /** 登记时预填、用户不可见的字段默认值。 */
  createDefaults?: Record<string, string>
  /** 由系统生成、登记时只读的字段。 */
  readonlyFields?: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type DeviceAvailability = {
  仪器编号: string
  仪器名称: string | null
  标定状态: string | null
  有效期至: string | null
  所属工地: string | null
  已登记: boolean
  可用: boolean
  不可用原因: string[]
  返标交接: { id: number; 交接单号: string; 返标批次: string; status: string; 返标日期: string; 返标时段: string }[]
  实际受领: {
    测试记录id: number
    测试编号: string
    操作人: string
    受领人: string
    受领时间: string
    实际设备号: string
    预计占用开始: string
    预计占用结束: string
  }[]
  预计占用时段: {
    测试记录id: number
    测试编号: string
    测试钻孔: string
    预约设备: string
    预计占用开始: string
    预计占用结束: string
    操作人: string
    状态: string
  }[]
  候补设备: EntryRow[]
}

export type CandidateDevice = {
  仪器编号: string
  仪器名称: string
  标定状态: string
  有效期至: string
  所属工地: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
