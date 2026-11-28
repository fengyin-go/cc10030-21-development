import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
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
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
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

export type BatchPort = {
  挂靠港口: string
  预计到港: string
  代理人员?: string
  备注说明?: string
}

export type CalendarStation = {
  港次序号: number
  挂靠记录id: number
  挂靠港口: string
  预计到港: string
  挂靠状态: string
  交接id: number | null
  预约状态: string
  凭据编号: string
  凭据状态: string
  泊位编号: string
  潮窗编号: string
  泊位状态: string
}

export type VoyageCalendar = {
  ok: boolean
  message?: string
  航次编号: number
  航次状态: string
  stations: CalendarStation[]
}

/** 代理在到港日历多选一组后续挂靠，一次提交批量交接。 */
export async function submitBatchHandovers(
  voyageId: number,
  ports: BatchPort[],
): Promise<ActionResult> {
  const response = await request('/api/port_call/batch-handovers', {
    method: 'POST',
    body: JSON.stringify({ voyage_id: voyageId, ports }),
  })
  return await response.json()
}

/** 值班员从航次的后续挂靠日历查看每站预约进度。 */
export async function loadVoyageCalendar(voyageId: number): Promise<VoyageCalendar> {
  const response = await request(`/api/voyage/${voyageId}/calendar`)
  if (!response.ok) throw new Error('挂靠日历读取失败')
  return await response.json()
}

export type TidalWindowResult = {
  ok: boolean
  港口名称: string
  潮窗编号: string
  可受理: boolean
  message: string
}

/** 试算潮窗是否会与其它船冲突；不传编号则返回一个可受理潮窗。 */
export async function probeTidalWindow(
  port: string,
  windowCode?: string,
): Promise<TidalWindowResult> {
  const response = await request('/api/berth/tidal-window', {
    method: 'POST',
    body: JSON.stringify({ port, window_code: windowCode ?? null }),
  })
  if (!response.ok) throw new Error('潮窗试算失败')
  return await response.json()
}
