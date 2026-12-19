-- Atomic Idempotent Budget Reconciliation (Release Lease + Commit Exact Actual Micro-USD)
-- KEYS[1]: budget_hash  KEYS[2]: leases_hash
-- ARGV[1]: reservation_id  ARGV[2]: reserved_micro_usd  ARGV[3]: actual_micro_usd  ARGV[4]: monthly_cap_micro_usd

local reservation_id = ARGV[1]
local fallback_reserved = tonumber(ARGV[2])
local actual_micro_usd = tonumber(ARGV[3])
local monthly_cap = tonumber(ARGV[4])

local raw_lease = redis.call("HGET", KEYS[2], reservation_id)
local spent = tonumber(redis.call("HGET", KEYS[1], "spent") or "0")
local reserved = tonumber(redis.call("HGET", KEYS[1], "reserved") or "0")

if not raw_lease then
    -- Idempotent no-op if already reconciled or reaped
    return math.max(0, monthly_cap - spent - reserved)
end

local sep = string.find(raw_lease, ":")
local lease_amt = fallback_reserved
if sep then
    lease_amt = tonumber(string.sub(raw_lease, 1, sep - 1))
end

redis.call("HDEL", KEYS[2], reservation_id)

local new_reserved = math.max(0, reserved - lease_amt)
local new_spent = spent + math.max(0, actual_micro_usd)

redis.call("HSET", KEYS[1], "reserved", new_reserved)
redis.call("HSET", KEYS[1], "spent", new_spent)

return math.max(0, monthly_cap - new_spent - new_reserved)
