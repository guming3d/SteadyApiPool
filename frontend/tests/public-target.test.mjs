import assert from "node:assert/strict"
import test from "node:test"

import { parseStoredTarget, PUBLIC_PRODUCTS, targetFromServiceId, targetFromView, targetHeader, targetStorageKey } from "../src/public-target.ts"

const target = { product: "apim", subscription_id: "11111111-1111-1111-1111-111111111111", resource_group: "rg-apim", gateway_name: "apim-pool", tenant_id: "t1" }
const aigw = { ...target, product: "aigateway", resource_group: "rg-aigw", gateway_name: "aigw-pool" }

test("the header carries the three parts, URL-encoded, and names an AI Gateway", () => {
  assert.equal(targetHeader(target), "11111111-1111-1111-1111-111111111111/rg-apim/apim-pool")
  assert.equal(targetHeader({ ...target, resource_group: "résumé(1)" }), "11111111-1111-1111-1111-111111111111/r%C3%A9sum%C3%A9(1)/apim-pool")
  assert.equal(targetHeader(aigw), "aigateway/11111111-1111-1111-1111-111111111111/rg-aigw/aigw-pool")
})

test("a chosen gateway comes from the target view or its ARM ID", () => {
  assert.deepEqual(targetFromView({ ...target, source: "browser", can_change: true }), target)
  assert.deepEqual(targetFromView({ ...aigw, source: "browser", can_change: true }), aigw)
  assert.equal(targetFromView({ ...target, product: "litellm", source: "saved", can_change: true }), null)
  assert.equal(targetFromView({ product: null, subscription_id: null, resource_group: null, gateway_name: null, tenant_id: null, source: "none", can_change: true }), null)
  const id = "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg-apim/providers/Microsoft.ApiManagement/service/apim-pool"
  assert.deepEqual(targetFromServiceId(id, "t1"), target)
  const gateway = "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg-aigw/providers/Microsoft.ApiManagement/aigateways/aigw-pool"
  assert.deepEqual(targetFromServiceId(gateway, "t1"), aigw)
  assert.equal(targetFromServiceId("/subscriptions/x/resourceGroups/y", null), null)
  assert.deepEqual([...PUBLIC_PRODUCTS], ["apim", "aigateway"])
})

test("stored targets are checked before use", () => {
  assert.deepEqual(parseStoredTarget(JSON.stringify(target)), target)
  assert.deepEqual(parseStoredTarget(JSON.stringify(aigw)), aigw)
  assert.deepEqual(parseStoredTarget(JSON.stringify({ ...target, tenant_id: undefined })), { ...target, tenant_id: null })
  // What browsers stored before AI Gateway (no product), and before both gateways were in one app.
  const { product, gateway_name, ...older } = target
  assert.deepEqual(parseStoredTarget(JSON.stringify({ ...older, gateway_name })), target)
  assert.deepEqual(parseStoredTarget(JSON.stringify({ ...older, apim_name: gateway_name })), target)
  for (const raw of [null, "", "not json", "[]", JSON.stringify({ ...target, gateway_name: "" }), JSON.stringify({ ...target, product: "litellm" })]) {
    assert.equal(parseStoredTarget(raw), null)
  }
  assert.equal(targetStorageKey("oid.tid"), "ai-gateway-pool:target:oid.tid")
  assert.equal(product, "apim")
})
