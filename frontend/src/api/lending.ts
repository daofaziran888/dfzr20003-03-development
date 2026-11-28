/** 参展出借与认证暂停回执接口：可签约性核对、合同流程、历史核验。 */
import { request } from './client'

export type Signability = {
  ok: boolean
  signable: boolean
  作品ID: number
  作品名称?: string
  认证类型?: string | null
  证书编号: string | null
  认证ID?: number | null
  证书版本?: number | null
  暂停回执: string | null
  message: string
}

export type LoanContract = {
  id: number
  办理编号: string
  status: string
  pending: boolean
  abnormal: boolean
  作品ID: number
  作品名称: string
  借展展览: string
  认证类型?: string | null
  受理专员: string
  受理日期: string
  签约日期: string | null
  交付日期: string | null
  完结日期: string | null
  证书编号: string | null
  认证ID: number | null
  证书版本: number | null
  暂停回执编号: string | null
  退回原因: string | null
}

export type LoanVerification = {
  ok: boolean
  verified: boolean
  办理编号: string
  合同状态: string
  证书编号?: string
  证书版本?: number | null
  签约日期?: string | null
  证书当前状态?: string
  仍为当前在用版本?: boolean
  message: string
}

async function post(path: string, body?: unknown) {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({ detail: '操作失败' }))
    throw new Error(detail.detail ?? '操作失败')
  }
  return response.json()
}

export async function getSignability(workId: number, authType?: string): Promise<Signability> {
  const query = authType ? `?auth_type=${encodeURIComponent(authType)}` : ''
  const response = await request(`/api/lending/works/${workId}/signability${query}`)
  if (!response.ok) throw new Error('可签约性核对失败')
  return response.json()
}

export async function listWorkLoans(workId: number): Promise<{
  ok: boolean
  total: number
  items: LoanContract[]
  in_flight: LoanContract[]
  in_flight_count: number
}> {
  const response = await request(`/api/lending/works/${workId}/loans`)
  if (!response.ok) throw new Error('出借台账读取失败')
  return response.json()
}

export function applyLoan(payload: {
  work_id: number
  exhibition?: string
  auth_type?: string | null
  handler?: string
}) {
  return post('/api/lending/loans', payload)
}

export function signLoan(loanId: number) {
  return post(`/api/lending/loans/${loanId}/sign`)
}

export function deliverLoan(loanId: number) {
  return post(`/api/lending/loans/${loanId}/deliver`)
}

export function finishLoan(loanId: number) {
  return post(`/api/lending/loans/${loanId}/finish`)
}

export function returnLoan(loanId: number, reason = '') {
  return post(`/api/lending/loans/${loanId}/return`, { reason })
}

export async function verifyLoan(loanId: number): Promise<LoanVerification> {
  const response = await request(`/api/lending/loans/${loanId}/verification`)
  if (!response.ok) throw new Error('历史核验失败')
  return response.json()
}

export type SuspensionReceipt = {
  id: number
  回执编号: string
  认证ID: number
  证书编号: string
  作品ID: number
  作品名称: string
  认证类型: string
  异议事由: string
  暂停状态: string
  办理日期: string
  解除日期: string | null
  替代证书编号: string | null
}

export async function listSuspensionReceipts(workId?: number) {
  const query = workId !== undefined ? `?work_id=${workId}` : ''
  const response = await request(`/api/lending/suspension-receipts${query}`)
  if (!response.ok) throw new Error('暂停回执读取失败')
  return response.json() as Promise<{ ok: boolean; total: number; items: SuspensionReceipt[] }>
}
