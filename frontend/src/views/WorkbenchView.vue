<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div v-if="meta.key === 'return_handover'" class="note-bar" data-testid="handover-hint">
      返标交接按设备台账勾选：只接受本工地实际登记且未停用的设备；与已预约测试占用冲突的设备会列为“下一批再送”，
      同设备已有生效交接单时拒绝重复提交。
    </div>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ displayCell(row, column) }}</td>
          <td>
            {{ row.status }}
            <button
              v-if="meta.key === 'in_situ_test' && row.预约设备"
              class="link"
              type="button"
              :data-testid="`check-${row.id}`"
              @click="showAvailability(String(row.预约设备), Number(row.id))"
            >
              查设备
            </button>
            <button
              v-else-if="meta.key === 'equipment_calib' && row.仪器编号"
              class="link"
              type="button"
              :data-testid="`check-${row.id}`"
              @click="showAvailability(String(row.仪器编号))"
            >
              查设备
            </button>
          </td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="triggerAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="availability" class="availability-panel" data-testid="availability-panel">
      <div class="availability-head">
        <strong>设备 {{ availability.仪器编号 }} 核对</strong>
        <span :class="['badge', availability.可用 ? 'badge-ok' : 'badge-bad']">
          {{ availability.可用 ? '可用' : '不可用' }}
        </span>
        <button class="link" type="button" data-testid="close-availability" @click="availability = null">关闭</button>
      </div>
      <p v-if="availability.不可用原因.length" class="error-text" data-testid="availability-blockers">
        {{ availability.不可用原因.join('；') }}
      </p>
      <dl class="availability-grid">
        <div><dt>标定状态</dt><dd>{{ availability.标定状态 ?? '—' }}</dd></div>
        <div><dt>有效期至</dt><dd>{{ availability.有效期至 ?? '—' }}</dd></div>
        <div><dt>实际受领</dt><dd data-testid="availability-claims">
          <template v-if="availability.实际受领.length">
            <span v-for="claim in availability.实际受领" :key="claim.测试记录id" class="pill">
              {{ claim.测试编号 }} · {{ claim.受领人 || '未登记' }} · {{ claim.受领时间 || '未记录' }}
            </span>
          </template>
          <template v-else>暂无受领</template>
        </dd></div>
        <div><dt>预计占用时段</dt><dd data-testid="availability-bookings">
          <template v-if="availability.预计占用时段.length">
            <span v-for="slot in availability.预计占用时段" :key="slot.测试记录id" class="pill">
              {{ slot.测试编号 }} · {{ slot.预计占用开始 || '未填' }} ~ {{ slot.预计占用结束 || '未填' }}
            </span>
          </template>
          <template v-else>暂无预约</template>
        </dd></div>
        <div><dt>候补设备</dt><dd data-testid="availability-substitutes">
          {{ availability.候补设备.length ? availability.候补设备.map((item) => item.仪器编号).join('、') : '暂无合格候补' }}
        </dd></div>
        <div><dt>返标交接</dt><dd>
          {{ availability.返标交接.length ? availability.返标交接.map((item) => `${item.交接单号}(${item.status})`).join('、') : '不在返标单中' }}
        </dd></div>
      </dl>
    </div>

    <div v-if="actionPrompt" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ actionPrompt.action }} · {{ actionPrompt.row.测试编号 }}</h3>
        <p class="page-desc">{{ actionPrompt.hint }}</p>
        <label v-if="actionPrompt.needDevice" class="create-field">
          <span>实际设备号</span>
          <input v-model="actionValues.实际设备号" data-testid="action-device" :placeholder="String(actionPrompt.row.预约设备 || '例如 E-12')" />
        </label>
        <label class="create-field">
          <span>受领人</span>
          <input v-model="actionValues.受领人" data-testid="action-holder" :placeholder="String(actionPrompt.row.操作人 || '现场试验员')" />
        </label>
        <label class="create-field" v-if="actionPrompt.action === '改约换机'">
          <span>新的预计占用开始</span>
          <input v-model="actionValues.预计占用开始" data-testid="action-start" placeholder="2026-12-02 13:00" />
        </label>
        <label class="create-field" v-if="actionPrompt.action === '改约换机'">
          <span>新的预计占用结束</span>
          <input v-model="actionValues.预计占用结束" data-testid="action-end" placeholder="2026-12-02 17:00" />
        </label>
        <p v-if="candidates.length" class="page-desc" data-testid="action-candidates">
          可用候补：<button v-for="item in candidates" :key="item.仪器编号" class="link" type="button" @click="actionValues.实际设备号 = item.仪器编号">{{ item.仪器编号 }}</button>
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionPrompt = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <template v-if="isMultiField(field)">
            <div v-if="pendingDevices.length" class="device-picker" data-testid="device-picker">
              <label v-for="device in pendingDevices" :key="device.仪器编号" class="device-option">
                <input
                  type="checkbox"
                  :value="device.仪器编号"
                  :checked="createDevices.includes(device.仪器编号)"
                  :disabled="!device.可选"
                  :data-testid="`pick-${device.仪器编号}`"
                  @change="toggleDevice(device.仪器编号)"
                />
                {{ device.仪器编号 }} · {{ device.仪器名称 }}
                <span :class="['pill', device.可选 ? '' : 'pill-muted']">{{ device.说明 }}</span>
              </label>
            </div>
            <input v-else v-model="createValues[field]" :data-testid="`create-${field}`" placeholder="E-12、E-13" />
          </template>
          <input
            v-else
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :readonly="isReadonlyField(field)"
            :required="!isReadonlyField(field) && meta.fields.slice(0, 3).includes(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text" data-testid="error-message">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadCandidates,
  loadEquipmentAvailability,
  loadTestAvailability,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { CandidateDevice, DeviceAvailability, EntryRow } from '@/data/types'

type ActionPrompt = {
  action: string
  row: EntryRow
  hint: string
  needDevice: boolean
}

type DeviceOption = {
  仪器编号: string
  仪器名称: string
  说明: string
  可选: boolean
}

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const createDevices = ref<string[]>([])
const pendingDevices = ref<DeviceOption[]>([])
const availability = ref<DeviceAvailability | null>(null)
const actionPrompt = ref<ActionPrompt | null>(null)
const actionValues = ref<Record<string, string>>({})
const acting = ref(false)
const candidates = ref<CandidateDevice[]>([])

const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function displayCell(row: EntryRow, column: string): string {
  const value = row[column]
  if (Array.isArray(value)) return value.join('、') || '—'
  if (value === undefined || value === null || value === '') return '—'
  return String(value)
}

function isMultiField(field: string): boolean {
  return Boolean(meta.multiFields?.includes(field))
}

function isReadonlyField(field: string): boolean {
  return Boolean(meta.readonlyFields?.includes(field))
}

function toggleDevice(no: string) {
  createDevices.value = createDevices.value.includes(no)
    ? createDevices.value.filter((item) => item !== no)
    : [...createDevices.value, no]
}

async function loadPendingDevices() {
  if (meta.key !== 'return_handover') return
  try {
    const ledger = await listEntries('equipment_calib')
    pendingDevices.value = ledger.items.map((row) => {
      const no = String(row.仪器编号 ?? '')
      const note = String(row.备注说明 ?? '')
      const stopped = row.status === '不合格'
      return {
        仪器编号: no,
        仪器名称: String(row.仪器名称 ?? ''),
        说明: stopped ? '已停用，不可返标' : String(row.status),
        可选: !stopped,
      }
    }).filter((item) => item.仪器编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '设备台账读取失败'
  }
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

async function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  createValues.value = { ...createValues.value, ...(meta.createDefaults ?? {}) }
  createDevices.value = []
  pendingDevices.value = []
  errorMessage.value = ''
  showCreate.value = true
  await loadPendingDevices()
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const values: Record<string, string | string[]> = { ...createValues.value }
    if (meta.multiFields?.length) {
      for (const field of meta.multiFields) {
        values[field] = [...createDevices.value]
      }
    }
    const result = await createEntry(meta.key, values)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function showAvailability(no: string, testId?: number) {
  errorMessage.value = ''
  try {
    availability.value = testId
      ? await loadTestAvailability(testId, no)
      : await loadEquipmentAvailability(no)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '设备状态读取失败'
  }
}

async function triggerAction(action: string, row: EntryRow) {
  if (meta.key === 'in_situ_test' && (action === '开始测试' || action === '改约换机')) {
    await promptTestAction(action, row)
    return
  }
  await executeAction(action, row, {})
}

async function promptTestAction(action: string, row: EntryRow) {
  actionValues.value = { 受领人: String(row.操作人 ?? '') }
  actionPrompt.value = {
    action,
    row,
    hint: action === '开始测试'
      ? '开测时核对当前有效的预约与标定状态；可先查设备，再决定用预约设备还是替代设备。'
      : '改约会保留原设备号，便于分别核对已开始的实测和改约后的实际设备。',
    needDevice: true,
  }
  candidates.value = []
  const booked = String(row.预约设备 ?? '')
  // 先展示这台测试预约设备的占用与受领情况，再给可以改约的候补。
  if (booked) await showAvailability(booked, Number(row.id))
  try {
    candidates.value = await loadCandidates('本工地', booked ? [booked] : [])
  } catch {
    candidates.value = []
  }
}

async function submitAction() {
  if (!actionPrompt.value) return
  await executeAction(actionPrompt.value.action, actionPrompt.value.row, { ...actionValues.value })
}

async function executeAction(action: string, row: EntryRow, values: Record<string, string>) {
  acting.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) throw new Error(result.message)
    actionPrompt.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
