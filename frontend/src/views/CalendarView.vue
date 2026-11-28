<template>
  <section class="page calendar-page">
    <header class="page-head">
      <div>
        <h2>后续挂靠日历 · 批量交接</h2>
        <p class="page-desc">
          值班员按航次查看每站预约进度；代理可多选后续挂靠一次批量交接，
          泊位安排从交接表落实潮窗，未实靠预约可释放归还。
        </p>
      </div>
    </header>

    <form class="filter-bar" @submit.prevent="reloadCalendar">
      <label class="filter-item">
        <span>航次编号</span>
        <select v-model.number="voyageId" data-testid="select-voyage" required>
          <option v-for="voyage in voyages" :key="String(voyage.id)" :value="Number(voyage.id)">
            航次 {{ voyage.id }}（{{ voyage['船舶编号'] }}）
          </option>
        </select>
      </label>
      <button class="btn primary" data-testid="load-calendar" type="submit">打开挂靠日历</button>
    </form>

    <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>

    <template v-if="calendar">
      <p class="status-legend">
        <span class="legend-item">航次状态：{{ calendar.航次状态 }}</span>
        <span class="legend-item">港次数：{{ calendar.stations.length }}</span>
      </p>

      <div class="analysis-bar">
        <button
          class="btn"
          data-testid="select-all-future"
          type="button"
          :disabled="!selectableStations.length"
          @click="toggleSelectAll"
        >
          {{ allSelected ? '取消全选' : '多选可交接港次' }}
        </button>
        <button
          class="btn primary"
          data-testid="batch-handover"
          type="button"
          :disabled="!selected.size || submitting"
          @click="openBatchModal"
        >
          {{ submitting ? '提交中…' : `批量交接选中港次（${selected.size}）` }}
        </button>
        <button class="btn ghost" type="button" :disabled="!selected.size" @click="selected.clear()">
          清空选择
        </button>
      </div>

      <table class="data-table calendar-table">
        <thead>
          <tr>
            <th>多选</th>
            <th>港次</th>
            <th>挂靠港口</th>
            <th>预计到港</th>
            <th>挂靠状态</th>
            <th>预约进度</th>
            <th>凭据</th>
            <th>泊位 / 潮窗</th>
            <th>办理</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="station in calendar.stations"
            :key="String(station.挂靠记录id)"
            :data-testid="`station-${station.挂靠港口}`"
            :class="{ selected: selected.has(station.挂靠港口) }"
          >
            <td>
              <input
                v-if="isSelectable(station)"
                type="checkbox"
                :data-testid="`pick-${station.挂靠港口}`"
                :checked="selected.has(station.挂靠港口)"
                @change="toggleStation(station.挂靠港口)"
              />
              <span v-else class="muted">—</span>
            </td>
            <td>第 {{ station.港次序号 }} 站</td>
            <td>{{ station.挂靠港口 }}</td>
            <td>{{ station.预计到港 }}</td>
            <td>{{ station.挂靠状态 }}</td>
            <td>
              <span class="status-pill" :data-status="station.预约状态">{{ station.预约状态 }}</span>
            </td>
            <td>
              <template v-if="station.凭据编号">
                {{ station.凭据编号 }}
                <small :class="station.凭据状态 === '已作废' ? 'error-text' : 'muted'">
                  （{{ station.凭据状态 }}）
                </small>
              </template>
              <span v-else class="muted">未交接</span>
            </td>
            <td>
              <template v-if="station.泊位编号">
                {{ station.泊位编号 }} / {{ station.潮窗编号 }}
                <small class="muted">（{{ station.泊位状态 }}）</small>
              </template>
              <span v-else class="muted">—</span>
            </td>
            <td class="row-actions">
              <button
                v-if="canReserve(station)"
                class="link"
                type="button"
                :data-testid="`reserve-${station.挂靠港口}`"
                @click="openReserveModal(station)"
              >
                申请潮窗预约
              </button>
              <button
                v-if="station.预约状态 === '已留窗' && station.交接id"
                class="link"
                type="button"
                :data-testid="`release-${station.挂靠港口}`"
                @click="releaseHandover(station)"
              >
                释放预约
              </button>
              <button
                v-if="station.交接id && station.预约状态 !== '已释放'"
                class="link"
                type="button"
                :data-testid="`probe-${station.挂靠港口}`"
                @click="probe(station)"
              >
                潮窗试算
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </template>

    <div v-if="showBatchModal" class="modal-backdrop" data-testid="batch-modal">
      <form class="modal" @submit.prevent="submitBatch">
        <h3>批量交接后续挂靠</h3>
        <p class="muted">将为选中港次生成未来港次交接单与一次性凭据：{{ [...selected].join('、') }}</p>
        <label class="create-field">
          <span>代理人员</span>
          <input v-model="batchAgent" data-testid="batch-agent" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showBatchModal = false">取消</button>
          <button class="btn primary" data-testid="submit-batch" type="submit" :disabled="submitting">
            确认批量交接
          </button>
        </div>
      </form>
    </div>

    <div v-if="showReserveModal" class="modal-backdrop" data-testid="reserve-modal">
      <form class="modal" @submit.prevent="submitReserve">
        <h3>为{{ reserveStation?.挂靠港口 }}申请潮窗预约</h3>
        <label class="create-field">
          <span>泊位编号</span>
          <input v-model="reserveBerth" data-testid="reserve-berth" required />
        </label>
        <label class="create-field">
          <span>靠泊船舶</span>
          <input v-model="reserveVessel" data-testid="reserve-vessel" required />
        </label>
        <label class="create-field">
          <span>指定潮窗（留空自动分配不冲突潮窗）</span>
          <input v-model="reserveWindow" data-testid="reserve-window" placeholder="如 东港-潮窗02" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showReserveModal = false">取消</button>
          <button class="btn primary" data-testid="submit-reserve" type="submit" :disabled="submitting">
            确认申请
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span v-if="infoMessage" class="muted">{{ infoMessage }}</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  listEntries,
  loadVoyageCalendar,
  probeTidalWindow,
  runAction as applyAction,
  submitBatchHandovers,
} from '@/api/backend-service'
import type { CalendarStation, VoyageCalendar } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const voyages = ref<EntryRow[]>([])
const voyageId = ref<number | null>(null)
const calendar = ref<VoyageCalendar | null>(null)
const selected = ref<Set<string>>(new Set())
const errorMessage = ref('')
const infoMessage = ref('')
const submitting = ref(false)

const showBatchModal = ref(false)
const batchAgent = ref('')
const showReserveModal = ref(false)
const reserveStation = ref<CalendarStation | null>(null)
const reserveBerth = ref('')
const reserveVessel = ref('')
const reserveWindow = ref('')

const selectableStations = computed(() =>
  (calendar.value?.stations ?? []).filter((station) => isSelectable(station)),
)
const allSelected = computed(
  () =>
    selectableStations.value.length > 0 &&
    selectableStations.value.every((station) => selected.value.has(station.挂靠港口)),
)

function isSelectable(station: CalendarStation): boolean {
  // 只有尚未交接、且未实靠/离港的未来港次才能进入批量交接
  return station.交接id === null && station.挂靠状态 !== '已离港'
}

function canReserve(station: CalendarStation): boolean {
  // 已交接、尚未留窗（待受理）且凭据有效时可申请泊位潮窗
  return station.交接id !== null && station.预约状态 === '待受理' && station.凭据状态 !== '已作废'
}

function toggleStation(port: string) {
  const next = new Set(selected.value)
  if (next.has(port)) next.delete(port)
  else next.add(port)
  selected.value = next
}

function toggleSelectAll() {
  if (allSelected.value) {
    selected.value = new Set()
  } else {
    selected.value = new Set(selectableStations.value.map((station) => station.挂靠港口))
  }
}

function openBatchModal() {
  errorMessage.value = ''
  showBatchModal.value = true
}

async function submitBatch() {
  if (voyageId.value === null) return
  submitting.value = true
  errorMessage.value = ''
  try {
    const ports = [...selected.value].map((port) => {
      const station = calendar.value?.stations.find((item) => item.挂靠港口 === port)
      return {
        挂靠港口: port,
        预计到港: station?.预计到港 ?? '',
        代理人员: batchAgent.value,
      }
    })
    const result = await submitBatchHandovers(voyageId.value, ports)
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = result.message
    showBatchModal.value = false
    selected.value = new Set()
    await reloadCalendar()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '批量交接失败'
  } finally {
    submitting.value = false
  }
}

function openReserveModal(station: CalendarStation) {
  reserveStation.value = station
  reserveBerth.value = ''
  reserveVessel.value = ''
  reserveWindow.value = ''
  errorMessage.value = ''
  showReserveModal.value = true
}

async function submitReserve() {
  if (!reserveStation.value || voyageId.value === null) return
  submitting.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry('berth', {
      港口名称: reserveStation.value.挂靠港口,
      泊位编号: reserveBerth.value,
      靠泊船舶: reserveVessel.value,
      关联交接: String(reserveStation.value.交接id ?? ''),
      潮窗编号: reserveWindow.value,
    })
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = `已为${reserveStation.value.挂靠港口}留窗：${result.entry?.['潮窗编号'] ?? ''}`
    showReserveModal.value = false
    await reloadCalendar()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '潮窗预约失败'
  } finally {
    submitting.value = false
  }
}

async function releaseHandover(station: CalendarStation) {
  errorMessage.value = ''
  try {
    const result = await applyAction('handover', Number(station.交接id), '释放预约')
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = result.message
    await reloadCalendar()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '释放失败'
  }
}

async function probe(station: CalendarStation) {
  errorMessage.value = ''
  try {
    const result = await probeTidalWindow(station.挂靠港口, station.潮窗编号 || undefined)
    infoMessage.value = result.message
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '潮窗试算失败'
  }
}

async function reloadCalendar() {
  if (voyageId.value === null) return
  errorMessage.value = ''
  try {
    calendar.value = await loadVoyageCalendar(voyageId.value)
    if (!calendar.value.ok) errorMessage.value = calendar.value.message ?? '日历读取失败'
    selected.value = new Set()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '挂靠日历读取失败'
  }
}

onMounted(async () => {
  try {
    const payload = await listEntries('voyage', {})
    voyages.value = payload.items
    if (voyages.value.length) {
      voyageId.value = Number(voyages.value[0].id)
      await reloadCalendar()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '航次列表读取失败'
  }
})
</script>

<style scoped>
.calendar-table td,
.calendar-table th {
  white-space: nowrap;
}
.status-pill {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  background: #eef2f7;
  color: #334155;
}
.status-pill[data-status='已留窗'] {
  background: #e0f2fe;
  color: #0369a1;
}
.status-pill[data-status='已实靠'] {
  background: #dcfce7;
  color: #15803d;
}
.status-pill[data-status='已释放'] {
  background: #fee2e2;
  color: #b91c1c;
}
.muted {
  color: #94a3b8;
}
</style>
