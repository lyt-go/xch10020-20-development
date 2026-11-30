import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  CandidateDevice,
  DeviceAvailability,
  EntryRow,
  OverviewResult,
  PageResult,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string | string[]>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

/** 设备返标/受领核对：能不能用、谁受领、预计占用时段、候补设备。 */
export async function loadEquipmentAvailability(no: string): Promise<DeviceAvailability> {
  const query = new URLSearchParams({ no })
  const response = await request(`/api/equipment_calib/availability?${query}`)
  if (!response.ok) throw new Error('设备状态读取失败')
  return (await response.json()) as DeviceAvailability
}

/** 开测前按测试记录回查它预约的设备。 */
export async function loadTestAvailability(
  testId: number,
  equipment = '',
): Promise<DeviceAvailability> {
  const query = new URLSearchParams(equipment ? { equipment } : {})
  const response = await request(`/api/in_situ_test/${testId}/availability?${query}`)
  if (!response.ok) throw new Error('预约设备状态读取失败')
  return (await response.json()) as DeviceAvailability
}

/** 本工地可用候补设备。 */
export async function loadCandidates(
  site: string,
  exclude: string[] = [],
): Promise<CandidateDevice[]> {
  const query = new URLSearchParams({ site, exclude: exclude.join(',') })
  const response = await request(`/api/equipment_calib/candidates?${query}`)
  if (!response.ok) throw new Error('候补设备读取失败')
  const result: { 设备: CandidateDevice[] } = await response.json()
  return result.设备
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
