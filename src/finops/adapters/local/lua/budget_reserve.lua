-- Atomic Sliding-Window RPM/TPM Rate Limit + Reserve-Execute-Reconcile Budget Lease
-- KEYS[1]: rl_rpm_curr  KEYS[2]: rl_rpm_prev  KEYS[3]: rl_tpm_curr  KEYS[4]: rl_tpm_prev
-- KEYS[5]: budget_hash  KEYS[6]: leases_hash
-- ARGV[1]: now_s                 ARGV[2]: elapsed_frac (0..1)
-- ARGV[3]: rpm_limit             ARGV[4]: tpm_limit
-- ARGV[5]: est_tokens            ARGV[6]: reservation_id
-- ARGV[7]: est_micro_usd         ARGV[8]: monthly_cap_micro_usd
-- ARGV[9]: lease_ttl_s

local now_s = tonumber(ARGV[1])
local elapsed_frac = tonumber(ARGV[2])
local rpm_limit = tonumber(ARGV[3])
local tpm_limit = tonumber(ARGV[4])
local est_tokens = tonumber(ARGV[5])
local reservation_id = ARGV[6]
local est_micro_usd = tonumber(ARGV[7])
local monthly_cap = tonumber(ARGV[8])
local lease_ttl_s = tonumber(ARGV[9])

local prev_weight = 1.0 - elapsed_frac

local rpm_curr = tonumber(redis.call("GET", KEYS[1]) or "0")
local rpm_prev = tonumber(redis.call("GET", KEYS[2]) or "0")
local effective_rpm = rpm_curr + (rpm_prev * prev_weight)

local tpm_curr = tonumber(redis.call("GET", KEYS[3]) or "0")
local tpm_prev = tonumber(redis.call("GET", KEYS[4]) or "0")
local effective_tpm = tpm_curr + (tpm_prev * prev_weight)

if (effective_rpm + 1) > rpm_limit or (effective_tpm + est_tokens) > tpm_limit then
    local retry_after = math.max(1, math.ceil((1.0 - elapsed_frac) * 60))
    return {0, "RATE_LIMITED", math.max(0, math.floor(rpm_limit - effective_rpm)), math.max(0, math.floor(tpm_limit - effective_tpm)), retry_after, 0}
end

-- Reap expired in-flight reservations to recover from crashed workers
local all_leases = redis.call("HGETALL", KEYS[6])
local reclaimed = 0
for i = 1, #all_leases, 2 do
    local lid = all_leases[i]
    local raw = all_leases[i + 1]
    local sep = string.find(raw, ":")
    if sep then
        local l_amt = tonumber(string.sub(raw, 1, sep - 1))
        local l_exp = tonumber(string.sub(raw, sep + 1))
        if l_exp <= now_s then
            redis.call("HDEL", KEYS[6], lid)
            reclaimed = reclaimed + l_amt
        end
    end
end

local spent = tonumber(redis.call("HGET", KEYS[5], "spent") or "0")
local reserved = tonumber(redis.call("HGET", KEYS[5], "reserved") or "0")
if reclaimed > 0 then
    reserved = math.max(0, reserved - reclaimed)
    redis.call("HSET", KEYS[5], "reserved", reserved)
end

if (spent + reserved + est_micro_usd) > monthly_cap then
    local remaining = math.max(0, monthly_cap - spent - reserved)
    return {0, "BUDGET_EXCEEDED", math.max(0, math.floor(rpm_limit - effective_rpm)), math.max(0, math.floor(tpm_limit - effective_tpm)), 0, remaining}
end

-- Commit sliding-window counters & atomic reservation lease
redis.call("INCR", KEYS[1])
redis.call("EXPIRE", KEYS[1], 120)
redis.call("INCRBY", KEYS[3], est_tokens)
redis.call("EXPIRE", KEYS[3], 120)

local new_reserved = reserved + est_micro_usd
redis.call("HSET", KEYS[5], "reserved", new_reserved)
redis.call("HSET", KEYS[6], reservation_id, tostring(est_micro_usd) .. ":" .. tostring(now_s + lease_ttl_s))

local remaining_after = math.max(0, monthly_cap - spent - new_reserved)
local rpm_rem = math.max(0, math.floor(rpm_limit - (effective_rpm + 1)))
local tpm_rem = math.max(0, math.floor(tpm_limit - (effective_tpm + est_tokens)))

return {1, "OK", rpm_rem, tpm_rem, 0, remaining_after}
