-- brain.lua — «мозг» бота: выбирает курс и буст, плавно доводит курсор до цели.
--
-- Геометрию лучей (индексы, веса, радиусы) считает эталонный brain.py и передаёт
-- сюда через init_rays(), поэтому оба движка видят побитово одинаковые точки.
-- Поле опасности приходит байтами (u8, 0..255, по строкам, С ПОЛЯМИ-рамкой):
--   0.3 в float == байт 77,  0.5 == байт 128  (пороги ниже подобраны точно под это).
--
-- Плавность, ради которой всё затевалось:
--   1) цель сглаживается EMA (cfg.mouse_easing) — гасит дёргания решений;
--   2) курс догоняет цель с ограниченной скоростью cfg.turn_rate_deg °/сек,
--      независимо от FPS (раньше курсор прыгал на 22° за один кадр);
--   3) курсор движется по дуге мелкими шагами (controller.py), а не телепортом.

local sqrt, abs = math.sqrt, math.abs
local cos, sin = math.cos, math.sin
local floor = math.floor
local atan = math.atan   -- Lua 5.4+: math.atan(y, x); в 5.3 это math.atan2

local function wrap(a)
    return (a + math.pi) % (2 * math.pi) - math.pi
end

local M = {}

-- ────────────────────────── приём геометрии из Python ──────────────────────────
-- Индексы приходят пачкой байтов (u16 little-endian, по 2 байта на индекс);
-- здесь они один раз расшифровываются в обычные Lua-таблицы.
-- Логический индекс элемента: ((angle-1)*n_radii + (rr-1))*n_lanes + lane.

local function unpack_u16(s, n)
    local t = {}
    local i = 1
    for k = 1, n do
        t[k] = s:byte(i) + s:byte(i + 1) * 256
        i = i + 2
    end
    return t
end

function M.init_rays(d)
    local rays = {}
    rays.n_angles = d.n_angles
    rays.n_radii = d.n_radii
    rays.n_lanes = 3
    local n_total = d.n_angles * d.n_radii * 3
    rays.ix = unpack_u16(d.ix, n_total)
    rays.iy = unpack_u16(d.iy, n_total)
    rays.weights = d.weights      -- веса радиусов (те же, что в эталоне)
    rays.radii = d.radii
    rays.angles = d.angles        -- углы направлений, радианы
    rays.ray_norm = d.ray_norm
    rays.n_critical = math.max(1, math.min(d.n_critical or 1, d.n_radii))
    rays.n_flee = math.max(1, math.min(d.n_flee or 1, d.n_radii))
    rays.sector = d.sector
    rays.pad = d.pad
    rays.cx, rays.cy = d.cx, d.cy
    rays.width, rays.height = d.width, d.height            -- кадр без рамки
    rays.width_padded = d.width_padded                     -- кадр с рамкой
    return rays
end

-- ────────────────────────── путь до еды свободен? ──────────────────────────

local function path_blocked(field, rays, fx, fy)
    -- 10 точек на отрезке от головы (центра) до еды; байт >= 77 == значение > 0.3.
    local wmax, hmax = rays.width - 1, rays.height - 1
    local pad, wp = rays.pad, rays.width_padded
    local step = (0.92 - 0.08) / 9
    for k = 0, 9 do
        local t = 0.08 + k * step
        local x = floor(rays.cx + t * fx + 0.5)
        local y = floor(rays.cy + t * fy + 0.5)
        if x < 0 then x = 0 elseif x > wmax then x = wmax end
        if y < 0 then y = 0 elseif y > hmax then y = hmax end
        local off = (y + pad) * wp + (x + pad) + 1
        if field:byte(off) >= 77 then
            return true
        end
    end
    return false
end

-- ────────────────────────── один шаг решения ──────────────────────────

-- state: { heading, target_smooth, wander_sign, last_food_time }
-- frame: { field = u8-байты (height_padded × width_padded), foods = {{x,y,area},...}, dt, time }

function M.step(rays, cfg, state, frame)
    local field = frame.field
    local wp = rays.width_padded
    local nR, nL = rays.n_radii, rays.n_lanes
    local nA = rays.n_angles
    local norm255 = 255.0 * rays.ray_norm

    -- 1. Цена лучей: взвешенная сумма поля; ближняя зона — по точкам.
    --    free-радиус: первый радиус, где хоть одна полоса упирается в тело.
    local crit_zone = rays.n_critical
    local cost, hard_pts, first_hit = {}, {}, {}
    for a = 1, nA do
        local base = (a - 1) * nR * nL
        local sum_cost = 0.0
        local first = nR
        local hard = 0
        for rr = 1, nR do
            local w = rays.weights[rr]
            local row = base + (rr - 1) * nL
            local blocked_row = false
            local in_crit = rr <= crit_zone
            for lane = 1, nL do
                local off = rays.iy[row + lane] * wp + rays.ix[row + lane] + 1
                local b = field:byte(off)
                sum_cost = sum_cost + b * w
                if b >= 77 then blocked_row = true end
                if in_crit and b >= 128 then hard = hard + 1 end
            end
            if blocked_row and rr < first then first = rr end
        end
        cost[a] = sum_cost / norm255
        first_hit[a] = first
        hard_pts[a] = hard
    end

    -- 2. Близкая опасность: доля «жёстких» точек в критической зоне.
    local n_crit_pts = math.max(1, crit_zone * nL)
    local hard_amount = {}
    for a = 1, nA do
        hard_amount[a] = hard_pts[a] / n_crit_pts
    end

    -- 3. Свободное место: докуда можно ехать без встречи с телом.
    local clearance = {}
    local denom = math.max(1.0, cfg.clearance_distance)
    for a = 1, nA do
        local t = 1.0 - rays.radii[first_hit[a]] / denom
        if t < 0 then t = 0 elseif t > 1 then t = 1 end
        clearance[a] = cfg.clearance_weight * t * t
    end

    -- 4. Еда в секторе вокруг направления: скопления сфер (крупный ореол) — приоритет,
    --    дисконт дистанции мягкий, чтобы дальняя «гроздь» перебивала шар под носом.
    --    Мелкая еда за чужим хвостом не учит вовсе, крупная — учится с весом 0.4.
    local gain = {}
    for a = 1, nA do gain[a] = 0.0 end
    local big_food = 600.0 * ((rays.height / 600.0) ^ 2)
    local foods = frame.foods
    if foods and #foods > 0 then
        state.last_food_time = frame.time   -- любая видимая еда сбрасывает «голод»
        for fi = 1, #foods do
            local f = foods[fi]
            local fx, fy, area = f[1], f[2], f[3]
            local dist = sqrt(fx * fx + fy * fy)
            if dist >= 4.0 and dist <= cfg.food_range then
                local blocked = path_blocked(field, rays, fx, fy)
                if not blocked or area >= big_food then
                    local fang = atan(fy, fx)
                    local denom
                    if area >= big_food then
                        denom = 0.8 * dist + 50.0   -- скопление «тянет» чуть дальше шаров
                    else
                        denom = dist + 40.0         -- одиночный шар — по чистой близости
                    end
                    for a = 1, nA do
                        local delta = wrap(fang - rays.angles[a])
                        if abs(delta) <= rays.sector then
                            local g = (area ^ 0.75) / denom * cos(delta) ^ 2
                            if blocked then g = g * 0.4 end
                            gain[a] = gain[a] + g
                        end
                    end
                end
            end
        end
    end

    -- 4a. Сглаживание «пользы» по направлениям (EMA): шары мигают на пороге видимости,
    --     и без сглаживания бот мечется между направлениями, не доедая до цели.
    if state.gain_ema == nil or #state.gain_ema ~= nA then
        local t = {}
        for a = 1, nA do t[a] = 0.0 end
        state.gain_ema = t
    end
    local max_gain = 0.0
    for a = 1, nA do
        state.gain_ema[a] = 0.35 * state.gain_ema[a] + 0.65 * gain[a]
        if state.gain_ema[a] > max_gain then max_gain = state.gain_ema[a] end
    end

    -- 5. Счёт направления: еда минус опасность, минус теснота, плюс инерция.
    local best_a, best_score = 1, -1e30
    local score_tbl = {}
    for a = 1, nA do
        local score = state.gain_ema[a]
                     - cfg.danger_weight * cost[a]
                     - cfg.hard_weight * hard_amount[a]
                     - clearance[a]
                     + cfg.momentum * cos(wrap(rays.angles[a] - state.heading))
        score_tbl[a] = score
        if score > best_score then
            best_score, best_a = score, a
        end
    end
    local target = rays.angles[best_a]

    -- 6. Давно нет еды — осматриваемся, но не слепо: медленно поворачиваем в сторону
    --    наименьшей опасности рядом с курсом (score уже учитывает тела и стену).
    if frame.time - state.last_food_time > cfg.wander_after_sec then
        local w_best_a, w_score = nil, -1e30
        for a = 1, nA do
            if abs(wrap(rays.angles[a] - state.heading)) <= math.pi / 2 then
                if score_tbl[a] > w_score then
                    w_score, w_best_a = score_tbl[a], a
                end
            end
        end
        local w_sign = 1.0
        if w_best_a ~= nil and wrap(rays.angles[w_best_a] - state.heading) < 0 then w_sign = -1.0 end
        target = state.heading + math.rad(cfg.wander_turn_deg) * w_sign
        if w_best_a ~= nil and hard_amount[w_best_a] > 0.5 then
            target = rays.angles[w_best_a]   -- рядом опасно со всех сторон — рушим туда
        end
    end

    -- 7. Сглаживание цели (EMA) — гасит дёрганье решений между близкими кадрами.
    local alpha = 1.0 - (cfg.mouse_easing or 0.0)
    local ts = state.target_smooth
    if ts == nil then
        state.target_smooth = target
    else
        state.target_smooth = ts + wrap(target - ts) * alpha
    end
    local target_smooth = state.target_smooth

    -- 8. Догоняем цель с ограниченной угловой скоростью (°/сек, независимо от FPS).
    local max_turn = math.rad(cfg.turn_rate_deg) * math.max(frame.dt, 1e-3)
    local diff = wrap(target_smooth - state.heading)
    if diff > max_turn then diff = max_turn end
    if diff < -max_turn then diff = -max_turn end
    local heading = wrap(state.heading + diff)
    state.heading = heading

    -- 9. Буст: опасность (байт >= 128) в ближней зоне сзади/сбоку — но не разгоняться,
    --     если прямо по курсу жёсткая опасность (иначе буст дотолкнёт в стену).
    local boost = false
    if cfg.boost_to_escape then
        local n_flee = rays.n_flee
        local rear_hit = false
        for a = 1, nA do
            local rel = wrap(rays.angles[a] - heading - math.pi)
            if abs(rel) <= math.pi / 2 then
                local base = (a - 1) * nR * nL
                for rr = 1, n_flee do
                    local row = base + (rr - 1) * nL
                    for lane = 1, nL do
                        local off = rays.iy[row + lane] * wp + rays.ix[row + lane] + 1
                        if field:byte(off) >= 128 then
                            rear_hit = true
                            break
                        end
                    end
                    if rear_hit then break end
                end
            end
            if rear_hit then break end
        end
        -- Прямо по курсу (±30°) жёсткая опасность? Тогда буст только помешает.
        local ahead_hit = false
        for a = 1, nA do
            if abs(wrap(rays.angles[a] - heading)) <= math.pi / 6 and hard_amount[a] >= 0.5 then
                ahead_hit = true
                break
            end
        end
        boost = rear_hit and not ahead_hit
    end

    return {
        heading = heading,
        target = target,
        target_smooth = target_smooth,
        boost = boost,
        food_gain = max_gain,
        danger = hard_amount[best_a],
        food_visible = (foods and #foods) or 0,
    }
end

return M
