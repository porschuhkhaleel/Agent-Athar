async function request(path, options) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    // Show the backend's own explanation (e.g. "already decided") instead of a bare status code.
    let detail = ''
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body)
    } catch {
      detail = res.statusText
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  return res.json()
}

const proposalCache = new Map()

function mapApprovalToProposal(row) {
  proposalCache.set(row.id, row)
  const payload = row.payload || {}
  const type = row.action_type
  const status = row.status === 'PENDING_APPROVAL' ? 'pending' : String(row.status || '').toLowerCase()
  const decision = {
    decidedAt: row.decided_at || null,
    documents: row.result?.documents || [],
    stockChanges: row.result?.stock_changes || [],
    dispatch: row.result?.dispatch || null,
    note: row.reviewer_note || null,
  }

  if (type === 'PURCHASE_ORDER') {
    const items = payload.items || []
    const first = items[0] || {}
    const totalQty = items.reduce((sum, x) => sum + Number(x.proposed_qty || 0), 0)
    return {
      id: row.id,
      item: items.length > 1 ? `${first.name || 'Supplier Order'} (+${items.length - 1} more)` : (first.name || 'Supplier Order'),
      sku: items.length > 1 ? `${items.length} SKUs · ${first.location || 'ALL'}` : `${first.sku || 'PO'} · ${first.location || 'ALL'}`,
      risk: payload.meets_minimum ? 'medium' : 'low',
      proposedQty: totalQty,
      batchExpiry: 'New stock (supplier order)',
      supplierPolicy: `${first.supplier || 'Distributor'} (min ${payload.min_order_jod ?? 50} JOD)`,
      valueJod: Number(payload.bundle_total_jod ?? 0).toFixed(2),
      status,
      aiReasoning: row.reasoning,
      actionType: type,
      ...decision,
    }
  }

  if (type === 'supplier_order') {
    return {
      id: row.id,
      item: payload.name || 'Supplier Order',
      sku: `${payload.sku || 'SUP'} · ${payload.branch || 'BR-1'}`,
      risk: 'medium',
      proposedQty: Number(payload.order_qty ?? 0),
      batchExpiry: `New stock (${payload.horizon_days ?? 30}-day cover)`,
      supplierPolicy: payload.source === 'iot_shelf_sensor' ? 'IoT Smart Shelf reorder' : '30-day demand forecast',
      valueJod: Number(payload.value_jod ?? 0).toFixed(2),
      status,
      aiReasoning: row.reasoning,
      actionType: type,
      ...decision,
    }
  }

  if (type === 'EXPIRY_TRIAGE') {
    const batches = payload.near_expiry_batches || []
    const first = batches[0] || {}
    const totalQty = batches.reduce((sum, x) => sum + Number(x.quantity || 0), 0)
    const totalJod = batches.reduce(
      (sum, x) => sum + Number(x.quantity || 0) * Number(x.unit_price_jod || 0),
      0
    )
    return {
      id: row.id,
      item: batches.length > 1 ? `${first.name || 'Expiry Triage'} (+${batches.length - 1} more)` : (first.name || 'Expiry Triage'),
      sku: `${first.sku || 'EXP'} · ${first.location || 'ALL'}`,
      risk: 'high',
      proposedQty: totalQty,
      batchExpiry: first.expiry_date || 'Near expiry',
      supplierPolicy: `${first.supplier || 'Distributor'} return / branch transfer`,
      valueJod: totalJod.toFixed(2),
      status,
      aiReasoning: row.reasoning,
      actionType: type,
      ...decision,
    }
  }

  if (type === 'expiry_redistribution') {
    return {
      id: row.id,
      item: payload.name || 'Expiry Redistribution',
      sku: `${payload.sku || 'EXP'} · ${payload.from_branch || 'BR-2'} to ${payload.to_branch || 'BR-1'}`,
      risk: 'high',
      proposedQty: Number(payload.qty ?? 0),
      batchExpiry: payload.expiry_date ? `${payload.expiry_date} (${payload.days_left ?? '?'}d left)` : 'Near expiry',
      supplierPolicy: `Move ${payload.from_branch || 'BR-2'} to ${payload.to_branch || 'BR-1'}`,
      valueJod: Number(payload.value_jod ?? 0).toFixed(2),
      status,
      aiReasoning: row.reasoning,
      actionType: type,
      ...decision,
    }
  }

  if (type === 'branch_transfer') {
    return {
      id: row.id,
      item: payload.name || 'Branch Transfer',
      sku: `${payload.sku || 'TRF'} · ${payload.from_branch || 'BR-2'} to ${payload.to_branch || 'BR-1'}`,
      risk: 'low',
      proposedQty: Number(payload.qty ?? 0),
      batchExpiry: 'Active stock transfer',
      supplierPolicy: `Patient request (${payload.from_branch || 'BR-2'} to ${payload.to_branch || 'BR-1'})`,
      valueJod: Number(payload.value_jod ?? 0).toFixed(2),
      status,
      aiReasoning: row.reasoning,
      actionType: type,
      ...decision,
    }
  }

  if (type === 'storage_quarantine') {
    return {
      id: row.id,
      item: `Storage Quarantine (${payload.name || payload.sku || 'Shelf'})`,
      sku: `${payload.sku || 'IOT'} · ${payload.branch || 'BR-1'}`,
      risk: 'high',
      proposedQty: Number(payload.current_qty ?? 1),
      batchExpiry: `Temp ${payload.temp_c ?? '--'} C · RH ${payload.humidity ?? '--'}%`,
      supplierPolicy: 'IoT Environment Guard · Hold & inspect',
      valueJod: Number(payload.value_jod ?? 0).toFixed(2),
      status,
      aiReasoning: row.reasoning,
      actionType: type,
      ...decision,
    }
  }

  const batches = payload.affected_batches || []
  const first = batches[0] || {}
  const totalQty = batches.reduce((sum, x) => sum + Number(x.quantity || 0), 0)
  return {
    id: row.id,
    item: `Cold-Chain Quarantine (${payload.zone || 'fridge'})`,
    sku: batches.length ? batches.map((b) => b.sku).join(', ') : (payload.zone || 'FRIDGE'),
    risk: 'high',
    proposedQty: totalQty,
    batchExpiry: first.expiry_date || 'Immediate quarantine check',
    supplierPolicy: `Store ${payload.store_status || 'closed'} · Hold & inspect`,
    valueJod: Number(payload.jod_at_risk ?? 0).toFixed(2),
    status,
    aiReasoning: row.reasoning,
    actionType: type,
    ...decision,
  }
}

// Pending proposals first, then the most recent decisions (so the result of a decision stays visible).
export async function getProposals() {
  const rows = await request('/api/approvals')
  const pending = rows.filter((r) => r.status === 'PENDING_APPROVAL')
  const decided = rows
    .filter((r) => r.status !== 'PENDING_APPROVAL')
    .sort((a, b) => String(b.decided_at || '').localeCompare(String(a.decided_at || '')))
    .slice(0, 6)
  return [...pending, ...decided].map(mapApprovalToProposal)
}

export async function getFlaggedRows() {
  const logs = await request('/api/audit-log?limit=50')
  const flagged = []
  for (const entry of logs) {
    const rows = entry?.details?.flagged_rows
    if (Array.isArray(rows)) {
      rows.forEach((r, idx) => {
        flagged.push({
          id: `${entry.id}-${idx}`,
          file: r.file || 'inventory_import',
          rowNumber: r.rowNumber ?? r.row ?? idx + 1,
          reason: r.reason || 'Flagged for human review',
          rawRow: r.rawRow ?? r,
        })
      })
    }
  }
  return flagged
}

export async function getTelemetry() {
  const rows = await request('/api/sensors/latest?limit=20')
  if (!rows.length) {
    return {
      source: 'no readings yet',
      updatedAt: 'Waiting for data',
      fridgeC: '--',
      roomC: '--',
      breach: false,
    }
  }

  const latestFridge = rows.find((r) => String(r.zone).toLowerCase() === 'fridge')
  const latestRoom = rows.find((r) => String(r.zone).toLowerCase() === 'room')
  const latest = latestFridge || latestRoom || rows[0]

  const fridgeC = latestFridge ? Number(latestFridge.temp_c) : '--'
  const roomC = latestRoom ? Number(latestRoom.temp_c) : '--'
  const breach =
    (typeof fridgeC === 'number' && fridgeC > 8.0) ||
    (typeof roomC === 'number' && roomC > 25.0)

  return {
    source: latest.source_mode || 'simulated',
    updatedAt: latest.recorded_at || '',
    fridgeC,
    roomC,
    breach,
  }
}

export async function decide(id, body) {
  const action = String(body?.action || '').toLowerCase()

  if (action === 'reject') {
    return request(`/api/approvals/${id}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision: 'REJECT' }),
    })
  }

  if (action === 'edit') {
    const raw = proposalCache.get(id)
    const editedPayload = raw?.payload ? JSON.parse(JSON.stringify(raw.payload)) : {}
    const newQty = Number(body.qty)

    if (Array.isArray(editedPayload.items) && editedPayload.items.length > 0) {
      const first = editedPayload.items[0]
      const oldQty = Number(first.proposed_qty || 0)
      const unitPrice = oldQty > 0 ? Number(first.line_jod || 0) / oldQty : 0
      first.proposed_qty = newQty
      if (unitPrice > 0) {
        first.line_jod = Number((newQty * unitPrice).toFixed(2))
        editedPayload.bundle_total_jod = Number(
          editedPayload.items.reduce((s, x) => s + Number(x.line_jod || 0), 0).toFixed(2)
        )
        editedPayload.meets_minimum =
          editedPayload.bundle_total_jod >= Number(editedPayload.min_order_jod ?? 50)
      }
    } else if (Array.isArray(editedPayload.near_expiry_batches) && editedPayload.near_expiry_batches.length > 0) {
      editedPayload.near_expiry_batches[0].quantity = newQty
    } else if (Array.isArray(editedPayload.affected_batches) && editedPayload.affected_batches.length > 0) {
      editedPayload.affected_batches[0].quantity = newQty
    } else if ('order_qty' in editedPayload) {
      editedPayload.order_qty = newQty
    } else if ('qty' in editedPayload) {
      editedPayload.qty = newQty
    }

    return request(`/api/approvals/${id}/decision`, {
      method: 'POST',
      body: JSON.stringify({
        decision: 'EDIT',
        edited_payload: editedPayload,
        note: `Updated quantity to ${newQty}`,
      }),
    })
  }

  return request(`/api/approvals/${id}/decision`, {
    method: 'POST',
    body: JSON.stringify({ decision: 'APPROVE' }),
  })
}

export const simulateBreach = () =>
  request('/api/sensor/simulate', {
    method: 'POST',
    body: JSON.stringify({
      zone: 'fridge',
      temp_c: 10.6,
      humidity_pct: 65.0,
      store_status: 'closed',
      samples: 3,
    }),
  })

export const resetSimulation = () =>
  request('/api/sensor/simulate', {
    method: 'POST',
    body: JSON.stringify({
      zone: 'fridge',
      temp_c: 4.1,
      humidity_pct: 48.0,
      store_status: 'open',
      samples: 3,
    }),
  })

export const seedDemo = (reset = true) =>
  request('/api/demo/seed', {
    method: 'POST',
    body: JSON.stringify({ reset }),
  })

export const runAdminAudit = (goal = 'Check low stock and expiring medicines') =>
  request('/api/admin/audit', {
    method: 'POST',
    body: JSON.stringify({ goal }),
  })

export const runPlanner = () =>
  request('/api/agent/run', {
    method: 'POST',
    body: JSON.stringify({ trigger_type: 'goal' }),
  })

export const pollHardware = () =>
  request('/api/sensor/poll', {
    method: 'POST',
    body: JSON.stringify({ zone: 'fridge', samples: 1 }),
  })

export const sendPatientMessage = (message) =>
  request('/api/patient/chat', {
    method: 'POST',
    body: JSON.stringify({ message }),
  })