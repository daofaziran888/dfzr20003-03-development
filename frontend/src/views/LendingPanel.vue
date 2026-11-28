<template>
  <section class="lending-panel" data-testid="lending-panel">
    <header class="panel-head">
      <h3>参展出借办理</h3>
      <button class="link" type="button" @click="reload">刷新</button>
    </header>

    <div class="lending-controls">
      <label class="create-field">
        <span>选择作品</span>
        <select v-model.number="workId" data-testid="lending-work-select" @change="reload">
          <option v-for="work in works" :key="Number(work.id)" :value="Number(work.id)">
            {{ work['作品名称'] }}（#{{ work.id }}）
          </option>
        </select>
      </label>
    </div>

    <!-- 认证处置状态 / 可签约性 -->
    <article v-if="signability" class="sign-card" :data-signable="signability.signable"
             data-testid="signability-card">
      <div class="sign-head">
        <strong>{{ signability.signable ? '可签约' : '不可签约' }}</strong>
        <span v-if="signability.证书编号" class="cert-no">证书 {{ signability.证书编号 }}</span>
        <span v-if="signability.暂停回执" class="receipt-no">暂停回执 {{ signability.暂停回执 }}</span>
      </div>
      <p class="sign-message">{{ signability.message }}</p>
    </article>

    <!-- 新出借受理 -->
    <form class="apply-form" @submit.prevent="submitApply">
      <h4>新出借受理（先给办理编号，签约时再核对证书）</h4>
      <div class="form-row">
        <label class="create-field">
          <span>借展展览</span>
          <input v-model="applyForm.exhibition" data-testid="loan-exhibition" placeholder="如：竹雕专题展" />
        </label>
        <label class="create-field">
          <span>认证类型（可选）</span>
          <input v-model="applyForm.auth_type" data-testid="loan-auth-type" placeholder="留空则不区分认证类型" />
        </label>
        <label class="create-field">
          <span>出借专员</span>
          <input v-model="applyForm.handler" data-testid="loan-handler" placeholder="办理人" />
        </label>
      </div>
      <button class="btn primary" data-testid="loan-apply" type="submit" :disabled="busy">
        受理出借申请
      </button>
    </form>

    <!-- 出借台账 -->
    <h4>出借台账（在途 {{ inFlightCount }} 笔）</h4>
    <table class="data-table">
      <thead>
        <tr>
          <th>办理编号</th>
          <th>借展展览</th>
          <th>当前状态</th>
          <th>锁定证书编号</th>
          <th>暂停回执</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="loan in loans" :key="loan.id" :data-testid="`loan-row-${loan.id}`">
          <td>{{ loan.办理编号 }}</td>
          <td>{{ loan.借展展览 || '—' }}</td>
          <td>{{ loan.status }}</td>
          <td>{{ loan.证书编号 || '—' }}</td>
          <td>{{ loan.暂停回执编号 || '—' }}</td>
          <td class="row-actions">
            <button v-if="loan.status === '已受理'" class="link" type="button"
                    data-testid="loan-sign" @click="onSign(loan.id)">签约</button>
            <button v-if="loan.status === '已签约'" class="link" type="button"
                    @click="onDeliver(loan.id)">交付</button>
            <button v-if="loan.status === '已交付'" class="link" type="button"
                    @click="onFinish(loan.id)">完结</button>
            <button v-if="loan.status === '已受理'" class="link danger" type="button"
                    @click="onReturn(loan.id)">退回受理单</button>
            <button v-if="loan.证书编号" class="link" type="button"
                    data-testid="loan-verify" @click="onVerify(loan.id)">核验证书</button>
          </td>
        </tr>
        <tr v-if="!loans.length">
          <td colspan="6" class="empty-state">该作品暂无出借记录</td>
        </tr>
      </tbody>
    </table>
    <p v-if="verification" class="verify-box" data-testid="verify-result">
      {{ verification.message }}
    </p>

    <!-- 暂停回执台账 -->
    <h4>认证暂停回执</h4>
    <table class="data-table">
      <thead>
        <tr>
          <th>回执编号</th>
          <th>证书编号</th>
          <th>认证类型</th>
          <th>异议事由</th>
          <th>状态</th>
          <th>替代证书</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="receipt in receipts" :key="receipt.id">
          <td>{{ receipt.回执编号 }}</td>
          <td>{{ receipt.证书编号 }}</td>
          <td>{{ receipt.认证类型 }}</td>
          <td>{{ receipt.异议事由 }}</td>
          <td>{{ receipt.暂停状态 }}</td>
          <td>{{ receipt.替代证书编号 || '—' }}</td>
        </tr>
        <tr v-if="!receipts.length">
          <td colspan="6" class="empty-state">暂无暂停回执</td>
        </tr>
      </tbody>
    </table>

    <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  applyLoan,
  deliverLoan,
  finishLoan,
  getSignability,
  listSuspensionReceipts,
  listWorkLoans,
  returnLoan,
  signLoan,
  verifyLoan,
  type LoanContract,
  type LoanVerification,
  type Signability,
  type SuspensionReceipt,
} from '@/api/lending'
import type { EntryRow } from '@/data/types'

const works = ref<EntryRow[]>([])
const workId = ref<number>(1)
const signability = ref<Signability | null>(null)
const loans = ref<LoanContract[]>([])
const inFlightCount = ref(0)
const receipts = ref<SuspensionReceipt[]>([])
const verification = ref<LoanVerification | null>(null)
const errorMessage = ref('')
const busy = ref(false)

const applyForm = ref({ exhibition: '', auth_type: '', handler: '' })

async function reload() {
  errorMessage.value = ''
  verification.value = null
  try {
    const [workPage, sign, loanPage, receiptPage] = await Promise.all([
      listEntries('creation_work', {}),
      getSignability(workId.value, applyForm.value.auth_type || undefined),
      listWorkLoans(workId.value),
      listSuspensionReceipts(workId.value),
    ])
    works.value = workPage.items
    if (!works.value.some((work) => Number(work.id) === workId.value) && works.value.length) {
      workId.value = Number(works.value[0].id)
    }
    signability.value = sign
    loans.value = loanPage.items
    inFlightCount.value = loanPage.in_flight_count
    receipts.value = receiptPage.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '出借面板加载失败'
  }
}

async function submitApply() {
  busy.value = true
  errorMessage.value = ''
  try {
    await applyLoan({
      work_id: workId.value,
      exhibition: applyForm.value.exhibition,
      auth_type: applyForm.value.auth_type || null,
      handler: applyForm.value.handler,
    })
    applyForm.value.exhibition = ''
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '受理失败'
  } finally {
    busy.value = false
  }
}

async function onSign(id: number) {
  try {
    await signLoan(id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '签约失败'
  }
}

async function onDeliver(id: number) {
  try {
    await deliverLoan(id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交付失败'
  }
}

async function onFinish(id: number) {
  try {
    await finishLoan(id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '完结失败'
  }
}

async function onReturn(id: number) {
  try {
    await returnLoan(id, '出借专员退回受理单')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '退回失败'
  }
}

async function onVerify(id: number) {
  try {
    verification.value = await verifyLoan(id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.lending-panel {
  margin-top: 20px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.lending-controls {
  margin: 10px 0;
  max-width: 320px;
}
.sign-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 14px;
}
.sign-card[data-signable='true'] {
  border-color: #16a34a;
  background: #f0fdf4;
}
.sign-card[data-signable='false'] {
  border-color: #dc2626;
  background: #fef2f2;
}
.sign-head {
  display: flex;
  gap: 12px;
  align-items: center;
}
.sign-message {
  margin: 6px 0 0;
  font-size: 13px;
}
.cert-no,
.receipt-no {
  font-size: 12px;
  color: var(--muted);
}
.apply-form {
  border: 1px dashed var(--border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 16px;
}
.form-row {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}
.form-row .create-field {
  flex: 1;
  min-width: 160px;
}
.verify-box {
  margin-top: 8px;
  padding: 8px 10px;
  background: #eff6ff;
  border-radius: 6px;
  font-size: 13px;
}
.link.danger {
  color: #b42318;
}
h4 {
  margin: 14px 0 8px;
}
</style>
