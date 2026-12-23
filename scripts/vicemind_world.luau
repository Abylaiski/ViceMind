--!strict
-- ViceMind — In-Game World Bridge & Executor (vicemind_world.luau v1.2)
-- Hot-reloads in 250 ms via VISE v0.9.0. VISE Luau ABI.

local ViseHelpers = require("vise_helpers")
local NpcDirector = require("npc_director")
local World = require("world_helpers")
local Vehicle = require("vehicle_helpers")
local WorldNav = require("world_nav")
local ok_ui, GameUI = pcall(require, "game_ui")
local ok_pc, PhoneComms = pcall(require, "phone_comms")

local phone_contacts: { [string]: any } = {}
if ok_pc and type(PhoneComms) == "table" and type(PhoneComms.contact) == "function" then
    local ok_c1, c1 = pcall(PhoneComms.contact, {
        id = "vicemind_carlos",
        name = "Карлос",
        subtitle = "Связной · Контракты",
        callable = true,
        textable = true,
    })
    if ok_c1 and c1 then phone_contacts.director = c1 end

    local ok_c2, c2 = pcall(PhoneComms.contact, {
        id = "vicemind_rico",
        name = "Рико",
        subtitle = "Командир охраны",
        callable = true,
        textable = true,
    })
    if ok_c2 and c2 then phone_contacts.squad = c2 end

    local ok_c3, c3 = pcall(PhoneComms.contact, {
        id = "vicemind_vcpd",
        name = "VCPD Сканер",
        subtitle = "Перехват рации",
        callable = false,
        textable = true,
    })
    if ok_c3 and c3 then phone_contacts.police = c3 end
end

local function show_hint(title: string, body: string, seconds: number?)
    if ok_ui and type(GameUI) == "table" and type(GameUI.hint) == "function" then
        pcall(GameUI.hint, title, body, seconds or 5.5)
    end
end

local function push_phone_sms(contact_key: string, text: string)
    local c = phone_contacts[contact_key] or phone_contacts.director
    if c and type(c.send_text) == "function" then
        pcall(function() c:send_text(text) end)
    end
end

local WALLET_PATHSET = 0x96F2DE61 -- PATHSET_PLAYER_CURRENCY (on-hand cash)
local BANK_PATHSET   = 0x545AA73A -- PATHSET_PLAYER_CURRENCY_BANK (BuckMe bank account)
local STASH_PATHSET  = 0xA1768710 -- PATHSET_PLAYER_CURRENCY_STASH (safehouse stash)
local GPS_SLOT = 3

local cast = NpcDirector.Director.new()
local blips = WorldNav.BlipTracker.new()
local last_emit = 0.0
local EMIT_INTERVAL = 0.5
local active_companions: { { handle: string, name: string, role: string, recruited: boolean?, blip_id: number? } } = {}
local active_hostiles: { { handle: string, name: string, role: string, blip_id: number? } } = {}
local squad_mode = "follow" -- "follow" | "hold" | "attack"
local squad_tick_accum = 0.0
local mission_tick_accum = 0.0
local active_mission: { title: string, total: number, killed: number, reward: number, active: boolean } = {
    title = "",
    total = 0,
    killed = 0,
    reward = 50000,
    active = false,
}
local last_mission_title = ""
local traffic_mode = "normal" -- "normal" | "ghost" | "chaos"

local WEAPON_HASHES: { [string]: number } = {
    petrolcan = 0x34A67B97, -- WEAPON_PETROLCAN (jerrycan)
    jerrycan  = 0x34A67B97,
    grenade   = 0x93E220BD, -- WEAPON_GRENADE
    molotov   = 0x24B17070, -- WEAPON_MOLOTOV
    pistol    = 0x1B06D571, -- WEAPON_PISTOL
    smg       = 0x2BE6766B, -- WEAPON_SMG
    shotgun   = 0x1D073A89, -- WEAPON_PUMPSHOTGUN
    rifle     = 0xBFEFFF6D, -- WEAPON_ASSAULTRIFLE
    carbine   = 0x83BF0278, -- WEAPON_CARBINERIFLE
    sniper    = 0x05FC3C11, -- WEAPON_SNIPERRIFLE
    rpg       = 0xB1CA77B1, -- WEAPON_RPG
    bat       = 0x958A4A8F, -- WEAPON_BAT
    knife     = 0x99B507EA, -- WEAPON_KNIFE
}

local function prune_dead_entries(list: { { handle: string, name: string, role: string, recruited: boolean?, blip_id: number? } }): number
    local removed = 0
    for i = #list, 1, -1 do
        local entry = list[i]
        local valid = type(entry.handle) == "string" and vise.native.handle_valid(entry.handle)
        if valid then
            local ok_d, is_dead = pcall(vise.native.call, "ENTITY::IS_ENTITY_DEAD", "h,b->b", entry.handle, false)
            if ok_d and is_dead == true then
                valid = false
            end
        end
        if not valid then
            if type(entry.blip_id) == "number" then
                pcall(function() blips:remove_blip(entry.blip_id :: number) end)
            end
            table.remove(list, i)
            removed += 1
        end
    end
    return removed
end

local function configure_bodyguard_ped(cand: string, player_ped: string, armed: boolean, cname: string)
    local grp = ViseHelpers.get_ped_group_index(player_ped)
    if grp and vise.native.handle_valid(grp) then
        pcall(ViseHelpers.set_ped_as_group_leader, player_ped, grp)
        pcall(ViseHelpers.set_ped_as_group_member, cand, grp)
        pcall(ViseHelpers.set_ped_never_leaves_group, cand, true)
    end
    pcall(vise.native.call, "PED::SET_PED_COMBAT_ABILITY", "h,i32->", cand, 2)
    pcall(vise.native.call, "PED::SET_PED_ACCURACY", "h,i32->", cand, 75)
    if armed then
        pcall(NpcDirector.give_loadout, cand, NpcDirector.LOADOUTS.POLICE_OFFICER)
    end
    local ok_b, bid = pcall(function()
        return blips:add_entity_blip(cand, {
            color = WorldNav.COLORS.BLUE,
            scale = 0.85,
        })
    end)
    local blip_id: number? = if ok_b and type(bid) == "number" then bid else nil
    table.insert(active_companions, {
        handle = cand,
        name = cname,
        role = "companion",
        recruited = true,
        blip_id = blip_id,
    })
    -- Immediately command bodyguard to follow player closely
    local slot = #active_companions
    local ox = if slot % 2 == 1 then -1.8 else 1.8
    local oy = -1.6 - (slot * 0.5)
    pcall(vise.native.call, "TASK::TASK_FOLLOW_TO_OFFSET_OF_ENTITY", "h,h,f32,f32,f32,f32,i32,f32,b->", cand, player_ped, ox, oy, 0.0, 4.0, -1, 2.5, true)
end

local function tick_squad_ai()
    if #active_companions == 0 then return end
    local ped = get_player_ped()
    if not ped then return end
    prune_dead_entries(active_companions)
    if #active_companions == 0 then return end

    local px, py, pz = get_entity_coords(ped)
    local my_veh = Vehicle.current_vehicle()
    local in_veh = my_veh ~= nil and Vehicle.is_valid_vehicle(my_veh)

    for idx, c in ipairs(active_companions) do
        local ch = c.handle
        if vise.native.handle_valid(ch) then
            local cx, cy, cz = get_entity_coords(ch)
            local dist = WorldNav.dist3d(px, py, pz, cx, cy, cz)
            if squad_mode == "follow" then
                if in_veh and my_veh then
                    local seat = idx - 1 -- 0 = front passenger, 1 = rear left, 2 = rear right
                    local ok_free, is_free = pcall(vise.native.call, "VEHICLE::IS_VEHICLE_SEAT_FREE", "h,i32->b", my_veh, seat)
                    if ok_free and is_free == true then
                        if dist > 22.0 then
                            pcall(vise.native.call, "PED::SET_PED_INTO_VEHICLE", "h,h,i32->", ch, my_veh, seat)
                        else
                            pcall(vise.native.call, "TASK::TASK_ENTER_VEHICLE", "h,h,i32,i32,f32,i32,i32->", ch, my_veh, 10000, seat, 2.5, 1, 0)
                        end
                    end
                else
                    if dist > 55.0 then
                        local ok_hd, hd = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEADING", "h->f32", ped)
                        local heading = if ok_hd and type(hd) == "number" then hd else 0.0
                        local tx, ty, tz = WorldNav.offset_from_heading(px, py, pz, heading, -2.5 - idx, (if idx % 2 == 1 then -1.5 else 1.5))
                        pcall(ViseHelpers.teleport_entity, ch, tx, ty, tz + 0.5)
                    elseif dist > 6.5 then
                        local ox = if idx % 2 == 1 then -1.8 else 1.8
                        local oy = -1.6 - (idx * 0.5)
                        pcall(vise.native.call, "TASK::TASK_FOLLOW_TO_OFFSET_OF_ENTITY", "h,h,f32,f32,f32,f32,i32,f32,b->", ch, ped, ox, oy, 0.0, 4.0, -1, 2.5, true)
                    end
                end
            elseif squad_mode == "attack" then
                prune_dead_entries(active_hostiles)
                if #active_hostiles > 0 then
                    pcall(NpcDirector.set_combat_target, ch, active_hostiles[1].handle)
                else
                    pcall(vise.native.call, "TASK::TASK_COMBAT_HATED_TARGETS", "h,f32,i32->", ch, 45.0, 0)
                end
            end
        end
    end
end

local function tick_mission_progress()
    if not active_mission.active then return end
    local removed = prune_dead_entries(active_hostiles)
    if removed > 0 then
        active_mission.killed += removed
        local remaining = #active_hostiles
        if remaining > 0 then
            show_subtitle(string.format("[КОНТРАКТ: %s] Врагов осталось: %d / %d", active_mission.title, remaining, active_mission.total), 4000)
        elseif active_mission.killed > 0 then
            local reward = active_mission.reward
            local title = active_mission.title
            active_mission.active = false
            last_mission_title = ""
            pcall(function() blips:cleanup() end)
            -- Re-attach blue blips for surviving companions
            for _, c in ipairs(active_companions) do
                if vise.native.handle_valid(c.handle) then
                    local ok_b, bid = pcall(function() return blips:add_entity_blip(c.handle, { color = WorldNav.COLORS.BLUE, scale = 0.85 }) end)
                    if ok_b and type(bid) == "number" then c.blip_id = bid end
                end
            end
            add_cash(reward)
            show_subtitle(string.format("[КОНТРАКТ ВЫПОЛНЕН: %s] Награда +$%d!", title, reward), 7000)
            show_hint("Контракт выполнен", string.format("%s\nНаграда: +$%d", title, reward), 6.5)
            push_phone_sms("director", string.format("Чистая работа по '%s'. Перевёл тебе +$%d.", title, reward))
            vise.log(string.format("[AI Engine] Mission '%s' completed! Paid +$%d", title, reward))
        end
    end
end

local function get_resident_ped_model(px: number, py: number, pz: number, player_ped: string): string
    local cand = query_closest_ped(px, py, pz, 60.0)
    if cand and cand ~= player_ped then
        local ok_m, model_hash = pcall(vise.native.call, "ENTITY::GET_ENTITY_MODEL", "h->u64", cand)
        if ok_m and type(model_hash) == "number" and model_hash ~= 0 then
            return string.format("0x%X", model_hash)
        end
    end
    return "player_zero"
end

local function get_player_ped(): string?
    if not vise.native.available() then return nil end
    local ok, ped = pcall(vise.native.call, "PLAYER::PLAYER_PED_ID", "->h")
    if ok and type(ped) == "string" and vise.native.handle_valid(ped) then
        return ped
    end
    return nil
end

local function get_entity_coords(ent: string): (number, number, number)
    local ok, x, y, z = pcall(vise.native.call, "ENTITY::GET_ENTITY_COORDS", "h,b->v3", ent, true)
    if ok and type(x) == "number" and type(y) == "number" and type(z) == "number" then
        return x, y, z
    end
    return 0.0, 0.0, 0.0
end

local function show_subtitle(text: string, duration_ms: number?)
    if type(vise.subtitle) == "table" and type(vise.subtitle.show) == "function" then
        pcall(vise.subtitle.show, text, duration_ms or 5500)
    end
end

local function add_cash(amount: number, account: string?): number?
    if not vise.native.available() then return nil end
    if type(vise.native.resolve) == "function" and vise.native.resolve("VISE::_ADD_CASH") == nil then
        return nil
    end
    local acc = string.lower(tostring(account or "wallet"))
    local bucket = WALLET_PATHSET
    if acc == "bank" or acc == "buckme" or acc == "card" then
        bucket = BANK_PATHSET
    elseif acc == "stash" or acc == "safe" then
        bucket = STASH_PATHSET
    end
    local ok, bal = pcall(vise.native.call, "VISE::_ADD_CASH", "u32,i64->i64", bucket, math.floor(amount))
    if ok and type(bal) == "number" then
        return bal
    end
    return nil
end

local function query_closest_ped(px: number, py: number, pz: number, radius: number): string?
    local out_ped = buffer.create(16)
    local ok, found = pcall(
        vise.native.call,
        "PED::GET_CLOSEST_PED",
        "v3,f32,b,b,buf,b,b,i32->b",
        px, py, pz, radius, true, true, out_ped, false, false, -1
    )
    if not ok or found ~= true then
        ok, found = pcall(
            vise.native.call,
            "PED::GET_CLOSEST_PED",
            "v3,f32,b,b,buf,b,b,b,b->b",
            px, py, pz, radius, true, true, out_ped, false, false, false, false
        )
    end
    if not ok or found ~= true then return nil end
    local cand = buffer.readstring(out_ped, 0, 16)
    if not vise.native.handle_valid(cand) then return nil end
    return cand
end

local function find_nearest_npc(player_ped: string, px: number, py: number, pz: number): { [string]: any }
    local cand = query_closest_ped(px, py, pz, 18.0)
    if not cand or cand == player_ped then
        return { found = false, dist = 0, is_male = true, voice = "npc" }
    end
    local cx, cy, cz = get_entity_coords(cand)
    local dx, dy, dz = cx - px, cy - py, cz - pz
    local dist = math.floor(math.sqrt(dx*dx + dy*dy + dz*dz) * 10) / 10
    local ok_m, is_male = pcall(vise.native.call, "PED::IS_PED_MALE", "h->b", cand)
    local male = if ok_m and type(is_male) == "boolean" then is_male else true
    return {
        found = true,
        dist = dist,
        is_male = male,
        voice = if male then "npc" else "npc_female",
    }
end

local function collect_state(): { [string]: any }
    local ped = get_player_ped()
    local x, y, z = 0.0, 0.0, 0.0
    local health = 100
    local wanted = 0
    local in_vehicle = false
    local speed_kmh = 0
    local heading_cardinal = "N"
    local veh_health = 100

    local nearest_npc: { [string]: any } = { found = false, dist = 0, is_male = true, voice = "npc" }
    if ped then
        x, y, z = get_entity_coords(ped)
        local ok_h, h = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEALTH", "h->i32", ped)
        if ok_h and type(h) == "number" then health = math.floor(h) end
        local ok_w, w = ViseHelpers.get_wanted_level(ped)
        if ok_w and type(w) == "number" then wanted = math.floor(w) end
        nearest_npc = find_nearest_npc(ped, x, y, z)
    end

    local veh = Vehicle.current_vehicle()
    if veh and Vehicle.is_valid_vehicle(veh) then
        in_vehicle = true
        local ok_s, spd = pcall(Vehicle.get_speed_kmh, veh)
        if ok_s and type(spd) == "number" then speed_kmh = math.floor(spd + 0.5) end
        local ok_rad, rad = pcall(Vehicle.get_heading_rad, veh)
        if ok_rad and type(rad) == "number" then
            heading_cardinal = Vehicle.heading_cardinal(rad)
        end
        local ok_vh, vh = pcall(Vehicle.get_health, veh)
        if ok_vh and type(vh) == "table" and vh.ok then veh_health = math.floor(vh.engine_pct) end
    end

    local clk_ok, hr, mn = pcall(World.get_clock)
    local hour = if clk_ok and type(hr) == "number" then hr else 12
    local minute = if clk_ok and type(mn) == "number" then mn else 0

    return {
        connected = true,
        ready = ped ~= nil,
        x = math.floor(x * 10) / 10,
        y = math.floor(y * 10) / 10,
        z = math.floor(z * 10) / 10,
        health = health,
        wanted_level = wanted,
        in_vehicle = in_vehicle,
        speed_kmh = speed_kmh,
        heading = heading_cardinal,
        vehicle_health = veh_health,
        hour = hour,
        minute = minute,
        companions = #active_companions,
        hostiles = #active_hostiles,
        director_npcs = cast:count(),
        mission = last_mission_title,
        nearest_npc = nearest_npc,
    }
end

local function recruit_nearest_npc(armed: boolean, custom_name: string?): boolean
    local ped = get_player_ped()
    if not ped then return false end
    prune_dead_entries(active_companions)
    if #active_companions >= 4 then
        show_subtitle("[ОХРАНА] Максимум 4 телохранителя уже в отряде!", 3500)
        return true
    end
    local px, py, pz = get_entity_coords(ped)
    local cand = query_closest_ped(px, py, pz, 65.0)
    if not cand or cand == ped then
        vise.log("[AI Engine] recruit_nearest_npc: no live pedestrian within 65m")
        return false
    end
    for _, existing in ipairs(active_companions) do
        if existing.handle == cand then
            vise.log("[AI Engine] recruit_nearest_npc: closest ped is already in squad")
            return false
        end
    end
    local ok_d, is_dead = pcall(vise.native.call, "ENTITY::IS_ENTITY_DEAD", "h,b->b", cand, false)
    if ok_d and is_dead == true then
        vise.log("[AI Engine] recruit_nearest_npc: closest ped is dead")
        return false
    end

    local cname = if type(custom_name) == "string" and #custom_name > 0 then custom_name else ("Охранник #" .. tostring(#active_companions + 1))
    -- Warp recruited ped nearby if they were >12m away so player immediately sees them!
    local cx, cy, cz = get_entity_coords(cand)
    if WorldNav.dist3d(px, py, pz, cx, cy, cz) > 12.0 then
        local ok_hd, hd = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEADING", "h->f32", ped)
        local heading = if ok_hd and type(hd) == "number" then hd else 0.0
        local tx, ty, tz = WorldNav.offset_from_heading(px, py, pz, heading, 3.0, 1.5)
        pcall(ViseHelpers.teleport_entity, cand, tx, ty, tz + 0.5)
    end
    squad_mode = "follow"
    configure_bodyguard_ped(cand, ped, armed, cname)
    vise.log("[AI Engine] Recruited live nearby NPC '" .. cname .. "' with BLUE blip & follow AI (armed=" .. tostring(armed) .. ")")
    return true
end

local function spawn_npc_near_player(opts: { [string]: any }, fallback_step: number?)
    local ped = get_player_ped()
    if not ped then return end
    local px, py, pz = get_entity_coords(ped)
    local sx = tonumber(opts.x)
    local sy = tonumber(opts.y)
    local sz = tonumber(opts.z)
    if not (sx and sy and sz) then
        local dist = tonumber(opts.distance) or 3.5
        local angle = math.random() * math.pi * 2.0
        sx = px + math.cos(angle) * dist
        sy = py + math.sin(angle) * dist
        sz = pz + 0.5
    end
    local step = fallback_step or 0
    local behavior = tostring(opts.behavior or "wander")
    local role = tostring(opts.role or "companion")
    local name = tostring(opts.name or "Companion")
    local default_model = get_resident_ped_model(px, py, pz, ped)
    local model = tostring(opts.model or default_model)
    local armed = opts.armed == true

    cast:spawn_async({
        model = model,
        x = sx :: number,
        y = sy :: number,
        z = sz :: number,
        snap_ground = true,
        mission_entity = true,
        timeout_ms = 3500,
        behavior = behavior :: any,
        loadout = if armed then NpcDirector.LOADOUTS.POLICE_OFFICER else nil,
        tag = role,
    }, function(spawned, err)
        if spawned and type(spawned) == "string" then
            if role == "hostile" then
                local ok_b, bid = pcall(function() return blips:add_entity_blip(spawned, { color = WorldNav.COLORS.RED, scale = 0.85 }) end)
                local blip_id: number? = if ok_b and type(bid) == "number" then bid else nil
                table.insert(active_hostiles, { handle = spawned, name = name, role = role, blip_id = blip_id })
            else
                squad_mode = "follow"
                configure_bodyguard_ped(spawned, ped, armed, name)
            end
            vise.log("[AI Engine] Spawned NPC '" .. name .. "' (" .. model .. ", " .. role .. ")")
        elseif step == 0 then
            vise.log("[AI Engine] Model '" .. model .. "' failed (" .. tostring(err) .. "), retrying with player_zero...")
            local fb = table.clone(opts)
            fb.model = "player_zero"
            spawn_npc_near_player(fb, 1)
        elseif step == 1 and role == "hostile" then
            -- Fallback: convert a live nearby pedestrian near event site into an armed hostile
            local live_cand = query_closest_ped(sx :: number, sy :: number, sz :: number, 60.0)
            if live_cand and live_cand ~= ped then
                if armed then
                    pcall(NpcDirector.give_loadout, live_cand, NpcDirector.LOADOUTS.POLICE_OFFICER)
                end
                pcall(NpcDirector.set_combat_target, live_cand, ped)
                local ok_b, bid = pcall(function() return blips:add_entity_blip(live_cand, { color = WorldNav.COLORS.RED, scale = 0.85 }) end)
                local blip_id: number? = if ok_b and type(bid) == "number" then bid else nil
                table.insert(active_hostiles, { handle = live_cand, name = name, role = "hostile", blip_id = blip_id })
                vise.log("[AI Engine] Converted live nearby ped into hostile '" .. name .. "' with RED blip")
            else
                vise.log("[AI Engine] Hostile spawn failed and no live ped near event site: " .. tostring(err))
            end
        else
            vise.log("[AI Engine] NPC spawn failed on fallback: " .. tostring(err))
        end
    end)
end

local function handle_action(payload: any)
    if type(payload) ~= "table" then return end
    local act = tostring(payload.action or "")
    local args = if type(payload.args) == "table" then payload.args else {}

    if type(payload.subtitle) == "string" and #payload.subtitle > 0 then
        show_subtitle(payload.subtitle, tonumber(payload.duration_ms) or 6000)
    end

    if act == "subtitle" or act == "" then
        return
    elseif act == "set_weather" then
        local w = tostring(args.weather or "clear")
        pcall(World.set_weather, w)
        vise.log("[AI Engine] Weather -> " .. w)
    elseif act == "set_time" then
        local h = math.clamp(math.floor(tonumber(args.hour) or 12), 0, 23)
        local m = math.clamp(math.floor(tonumber(args.minute) or 0), 0, 59)
        pcall(World.set_clock, h, m, 0, true)
        vise.log(string.format("[AI Engine] Time -> %02d:%02d", h, m))
    elseif act == "add_money" then
        local amt = math.clamp(math.floor(tonumber(args.amount) or 5000), -100000000, 100000000)
        local acc = tostring(args.account or "wallet")
        local bal = add_cash(amt, acc)
        vise.log("[AI Engine] Cash [" .. acc .. "] +" .. tostring(amt) .. " -> balance=" .. tostring(bal))
    elseif act == "give_loadout" then
        local ped = get_player_ped()
        if ped then
            pcall(NpcDirector.give_loadout, ped, NpcDirector.LOADOUTS.POLICE_OFFICER)
            vise.log("[AI Engine] Police loadout given to player")
        end
    elseif act == "give_weapon" then
        local ped = get_player_ped()
        local wname = string.lower(tostring(args.weapon or "pistol"))
        local ammo = math.clamp(math.floor(tonumber(args.ammo) or 100), 1, 9999)
        local whash = WEAPON_HASHES[wname]
        if ped and whash then
            pcall(vise.native.call, "WEAPON::GIVE_WEAPON_TO_PED", "h,u32,i32,b,b->", ped, whash, ammo, false, true)
            vise.log("[AI Engine] Gave weapon '" .. wname .. "' (ammo=" .. tostring(ammo) .. ")")
        elseif ped then
            pcall(NpcDirector.give_loadout, ped, NpcDirector.LOADOUTS.POLICE_OFFICER)
            vise.log("[AI Engine] Unknown weapon '" .. wname .. "', fell back to police loadout")
        end
    elseif act == "refill_ammo" then
        local ped = get_player_ped()
        if ped and type(vise.weapon) == "table" and type(vise.weapon.ammo_catalog) == "function" then
            local ok_cat, cat = pcall(vise.weapon.ammo_catalog)
            if ok_cat and type(cat) == "table" and type(cat.ammo) == "table" then
                local filled = 0
                for _, entry in ipairs(cat.ammo) do
                    if type(entry.hash) == "number" and entry.hash ~= 0 then
                        local ok_a = pcall(vise.native.call, "WEAPON::SET_PED_AMMO_BY_TYPE", "h,u32,i32->", ped, entry.hash, 500)
                        if ok_a then filled += 1 end
                    end
                end
                vise.log("[AI Engine] Refilled ammo types: " .. tostring(filled))
            end
        end
    elseif act == "set_time_scale" then
        local s = tonumber(args.scale) or 1.0
        pcall(World.set_time_scale, s)
    elseif act == "trigger_lightning" then
        pcall(World.trigger_lightning)
    elseif act == "clear_wanted" then
        local ped = get_player_ped()
        if ped then
            pcall(ViseHelpers.clear_wanted_level, ped)
            pcall(vise.native.call, "LAW::_ABSOLVE_PED_RECOGNITION", "h->", ped)
            pcall(vise.native.call, "LAW::_ABSOLVE_PED_CRIMES", "h->", ped)
            pcall(vise.native.call, "LAW::_ABSOLVE_PED_FROM_WITNESSES", "h->", ped)
            pcall(vise.native.call, "LAW::_CLEAR_CRIME_RECORD_FOR_PED", "h->", ped)
            pcall(vise.native.call, "LAW::_DISCARD_CRIMES_OF_PED", "h->", ped)
            pcall(vise.native.call, "LAW::_END_LAW_RESPONSE_FOR_PED", "h->", ped)
            pcall(vise.native.call, "LAW::_RESET_WANTED_ESCAPE_TIME", "h->", ped)
            -- Restore max wanted level to 6 so natural police response still functions later
            pcall(vise.native.call, "PLAYER::SET_MAX_WANTED_LEVEL", "i32->", 6)
            vise.log("[AI Engine] Wanted + recognition/crimes absolved (max wanted restored to 6)")
        end
    elseif act == "set_wanted" then
        local ped = get_player_ped()
        local lvl = math.clamp(math.floor(tonumber(args.level) or 2), 0, 6)
        if ped then
            pcall(vise.native.call, "PLAYER::SET_MAX_WANTED_LEVEL", "i32->", if lvl == 0 then 0 else 6)
            pcall(ViseHelpers.set_wanted_level, ped, lvl)
            if lvl == 0 then pcall(ViseHelpers.clear_wanted_level, ped) end
            vise.log("[AI Engine] Wanted -> " .. tostring(lvl))
        end
    elseif act == "heal_player" then
        local ped = get_player_ped()
        if ped then
            pcall(ViseHelpers.set_entity_health, ped, 200)
            pcall(ViseHelpers.set_ped_armour_all_zones, ped, 100.0)
            vise.log("[AI Engine] Player healed + armor 100")
        end
    elseif act == "repair_vehicle" then
        local veh = Vehicle.current_vehicle()
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(Vehicle.repair, veh)
            pcall(Vehicle.clean, veh)
            pcall(Vehicle.flip_upright, veh)
            vise.log("[AI Engine] Vehicle repaired")
        end
    elseif act == "boost_vehicle" then
        local veh = Vehicle.current_vehicle()
        if veh and Vehicle.is_valid_vehicle(veh) then
            local delta = tonumber(args.kmh) or 60.0
            pcall(Vehicle.apply_boost, veh, Vehicle.kmh_to_mps(delta))
            vise.log("[AI Engine] Vehicle boosted +" .. tostring(delta) .. " km/h")
        end
    elseif act == "refuel_vehicle" then
        local veh = Vehicle.current_vehicle()
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(ViseHelpers.set_petrol_level_fraction, veh, 1.0)
            vise.log("[AI Engine] Vehicle refueled 100%")
        end
    elseif act == "fill_nitro" then
        local veh = Vehicle.current_vehicle()
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(ViseHelpers.override_nitrous_capacity, veh, 1.0)
            pcall(ViseHelpers.set_nitrous_level, veh, 1.0)
            vise.log("[AI Engine] Nitrous filled 100%")
        end
    elseif act == "infinite_ammo" then
        local ped = get_player_ped()
        local on = args.enabled ~= false
        if ped then
            pcall(ViseHelpers.set_infinite_ammo_all, ped, on)
            pcall(ViseHelpers.set_infinite_ammo_clip, ped, on)
            vise.log("[AI Engine] Infinite ammo -> " .. tostring(on))
        end
    elseif act == "explosive_ammo" then
        local on = args.enabled ~= false
        pcall(ViseHelpers.set_explosive_ammo_cheat, on)
        vise.log("[AI Engine] Explosive ammo -> " .. tostring(on))
    elseif act == "fire_ammo" then
        local on = args.enabled ~= false
        pcall(ViseHelpers.set_fire_ammo_cheat, on)
        vise.log("[AI Engine] Fire ammo -> " .. tostring(on))
    elseif act == "teleport_waypoint" then
        local ped = get_player_ped()
        if ped and ViseHelpers.is_waypoint_active() then
            local ok_wp, wx, wy, wz = ViseHelpers.get_waypoint_coords()
            if ok_wp then
                local ent = Vehicle.current_vehicle() or ped
                local gz = WorldNav.resolve_ground_z(wx, wy, wz + 50.0, wz)
                pcall(ViseHelpers.teleport_entity, ent, wx, wy, gz + 1.2)
                vise.log(string.format("[AI Engine] Teleported to waypoint (%.1f, %.1f, %.1f)", wx, wy, gz))
            end
        end
    elseif act == "super_player" then
        local ped = get_player_ped()
        local on = args.enabled ~= false
        if ped then
            pcall(ViseHelpers.set_infinite_stamina, ped, on)
            pcall(ViseHelpers.set_no_ragdoll, ped, on)
            pcall(ViseHelpers.set_seatbelt, ped, on)
            pcall(ViseHelpers.set_never_drown, ped, on)
            vise.log("[AI Engine] Super player -> " .. tostring(on))
        end
    elseif act == "water_level" then
        local offset = math.clamp(tonumber(args.offset) or 0.0, -5.0, 25.0)
        local storm = math.clamp(math.floor(tonumber(args.beaufort) or (if offset > 1.0 then 11 else -1)), -1, 12)
        pcall(ViseHelpers.set_global_water_height_offset, offset)
        if storm >= 0 then
            pcall(ViseHelpers.override_ocean_beaufort_scale, storm, true)
        else
            pcall(ViseHelpers.override_ocean_beaufort_scale, -1, false)
        end
        vise.log("[AI Engine] Water offset -> " .. tostring(offset) .. " (beaufort=" .. tostring(storm) .. ")")
    elseif act == "traffic_mode" then
        traffic_mode = tostring(args.mode or "normal")
        vise.log("[AI Engine] Traffic mode -> " .. traffic_mode)
    elseif act == "clean_player" then
        local ped = get_player_ped()
        if ped then
            pcall(vise.native.call, "PED::CLEAR_PED_BLOOD_DAMAGE", "h->", ped)
            pcall(vise.native.call, "PED::CLEAR_PED_ENV_DIRT", "h->", ped)
            pcall(vise.native.call, "PED::CLEAR_PED_WETNESS", "h->", ped)
            pcall(vise.native.call, "PED::_SET_OUTFIT_DIRT_LEVEL", "h,f32->", ped, 0.0)
            pcall(vise.native.call, "PED::_SET_OUTFIT_WETNESS_LEVEL", "h,f32->", ped, 0.0)
            pcall(ViseHelpers.remove_wetness)
            vise.log("[AI Engine] Player & outfit cleaned (blood/dirt/wetness cleared)")
        end
    elseif act == "god_mode" then
        local ped = get_player_ped()
        local on = args.enabled ~= false
        if ped then
            pcall(vise.native.call, "PLAYER::SET_PLAYER_INVINCIBLE", "i32,b->", 0, on)
            pcall(vise.native.call, "ENTITY::SET_ENTITY_INVINCIBLE", "h,b->", ped, on)
            pcall(ViseHelpers.set_no_critical_hits, ped, on)
            vise.log("[AI Engine] God mode -> " .. tostring(on))
        end
    elseif act == "invisible" then
        local ped = get_player_ped()
        local on = args.enabled ~= false
        if ped then
            pcall(vise.native.call, "ENTITY::SET_ENTITY_VISIBLE", "h,b,b->", ped, not on, false)
            vise.log("[AI Engine] Invisible -> " .. tostring(on))
        end
    elseif act == "ignore_player" then
        local on = args.enabled ~= false
        pcall(vise.native.call, "PLAYER::SET_POLICE_IGNORE_PLAYER", "i32,b->", 0, on)
        pcall(vise.native.call, "PLAYER::SET_EVERYONE_IGNORE_PLAYER", "i32,b->", 0, on)
        vise.log("[AI Engine] Ignore player -> " .. tostring(on))
    elseif act == "run_speed" then
        local mult = math.clamp(tonumber(args.mult) or 1.45, 0.5, 2.5)
        if math.abs(mult - 1.0) < 0.05 then
            pcall(vise.native.call, "PLAYER::_RESET_SCRIPTED_PLAYER_MOVE_SPEED_MULTIPLIER", "i32->", 0)
        else
            pcall(vise.native.call, "PLAYER::_SET_SCRIPTED_PLAYER_MOVE_SPEED_MULTIPLIER", "i32,f32->", 0, mult)
        end
        vise.log("[AI Engine] Run speed mult -> " .. tostring(mult))
    elseif act == "drunk_mode" then
        local ped = get_player_ped()
        local on = args.enabled ~= false
        if ped then
            if on then
                pcall(vise.native.call, "PED::_SET_PED_DRUNKNESS", "h,f32->", ped, 1.0)
            else
                pcall(vise.native.call, "PED::_RESET_PED_DRUNKNESS", "h->", ped)
            end
            vise.log("[AI Engine] Drunk mode -> " .. tostring(on))
        end
    elseif act == "damage_multiplier" then
        local ped = get_player_ped()
        local mult = math.clamp(tonumber(args.mult) or 10.0, 0.1, 50.0)
        if ped then
            pcall(ViseHelpers.set_outgoing_damage_multiplier, ped, mult)
            vise.log("[AI Engine] Outgoing damage mult -> " .. tostring(mult))
        end
    elseif act == "vehicle_god" then
        local veh = Vehicle.current_vehicle()
        local on = args.enabled ~= false
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(vise.native.call, "ENTITY::SET_ENTITY_INVINCIBLE", "h,b->", veh, on)
            pcall(vise.native.call, "VEHICLE::SET_VEHICLE_TYRES_CAN_BURST", "h,b->", veh, not on)
            vise.log("[AI Engine] Vehicle god mode -> " .. tostring(on))
        end
    elseif act == "vehicle_gravity" then
        local veh = Vehicle.current_vehicle()
        local on = args.enabled ~= false
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(vise.native.call, "VEHICLE::SET_VEHICLE_GRAVITY", "h,b->", veh, on)
            vise.log("[AI Engine] Vehicle gravity -> " .. tostring(on))
        end
    elseif act == "no_gravity" then
        local ped = get_player_ped()
        local on = args.enabled ~= false
        local ent = Vehicle.current_vehicle() or ped
        if ent then
            pcall(vise.native.call, "ENTITY::SET_ENTITY_HAS_GRAVITY", "h,b->", ent, not on)
            vise.log("[AI Engine] No gravity -> " .. tostring(on))
        end
    elseif act == "vehicle_lights" then
        local veh = Vehicle.current_vehicle()
        local on = args.enabled ~= false
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(ViseHelpers.set_vehicle_all_lights_on, veh, on)
            vise.log("[AI Engine] Vehicle lights -> " .. tostring(on))
        end
    elseif act == "vehicle_lock" then
        local veh = Vehicle.current_vehicle()
        local locked = args.locked ~= false
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(ViseHelpers.set_vehicle_doors_locked, veh, if locked then 2 else 1)
            vise.log("[AI Engine] Vehicle doors locked -> " .. tostring(locked))
        end
    elseif act == "explode_vehicle" then
        local veh = Vehicle.current_vehicle()
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(vise.native.call, "VEHICLE::EXPLODE_VEHICLE", "h,b,b->", veh, true, false)
            vise.log("[AI Engine] Vehicle exploded")
        end
    elseif act == "clean_vehicle" then
        local veh = Vehicle.current_vehicle()
        if veh and Vehicle.is_valid_vehicle(veh) then
            pcall(Vehicle.clean, veh)
            pcall(Vehicle.flip_upright, veh)
            vise.log("[AI Engine] Vehicle cleaned & flipped")
        end
    elseif act == "pause_clock" then
        local on = args.paused ~= false
        pcall(World.pause_clock, on)
        vise.log("[AI Engine] Clock paused -> " .. tostring(on))
    elseif act == "clear_area" then
        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            local rad = math.clamp(tonumber(args.radius) or 80.0, 10.0, 300.0)
            pcall(ViseHelpers.clear_area, px, py, pz, rad, true)
            vise.log("[AI Engine] Cleared area radius=" .. tostring(rad))
        end
    elseif act == "wind_speed" then
        local spd = math.clamp(tonumber(args.speed) or 12.0, 0.0, 50.0)
        pcall(ViseHelpers.set_wind_speed, spd)
        vise.log("[AI Engine] Wind speed -> " .. tostring(spd))
    elseif act == "open_parachute" then
        local ped = get_player_ped()
        if ped then
            pcall(vise.native.call, "TASK::TASK_PARACHUTE", "h,b,b->", ped, true, true)
            pcall(vise.native.call, "PED::FORCE_PED_TO_OPEN_PARACHUTE", "h->", ped)
            vise.log("[AI Engine] Parachute triggered")
        end
    elseif act == "destroy_heli" then
        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            local my_veh = Vehicle.current_vehicle()
            local blown = false
            -- Search sky above player for helicopters/aircraft (flags 127 / 70 / 391575)
            for _, fl in ipairs({ 391575, 127, 70 }) do
                local ok_v, veh = pcall(
                    vise.native.call,
                    "VEHICLE::GET_CLOSEST_VEHICLE",
                    "v3,f32,u32,i32->h",
                    px, py, pz + 55.0, 280.0, 0, fl
                )
                if ok_v and veh and vise.native.handle_valid(veh) and veh ~= my_veh then
                    local ok_m, model_hash = pcall(vise.native.call, "ENTITY::GET_ENTITY_MODEL", "h->u32", veh)
                    local is_heli = false
                    if ok_m and type(model_hash) == "number" and model_hash ~= 0 then
                        local ok_h, hflag = pcall(vise.native.call, "VEHICLE::IS_THIS_MODEL_A_HELI", "u32->b", model_hash)
                        if ok_h and hflag == true then
                            is_heli = true
                        end
                    end
                    local hx, hy, hz = get_entity_coords(veh)
                    if is_heli or hz > pz + 18.0 then
                        pcall(vise.native.call, "VEHICLE::EXPLODE_VEHICLE", "h,b,b->", veh, true, false)
                        pcall(vise.native.call, "FIRE::ADD_EXPLOSION", "v3,i32,f32,b,b,f32->", hx, hy, hz, 2, 1.0, true, false, 1.0)
                        vise.log(string.format("[AI Engine] Helicopter shot down at (%.1f, %.1f, %.1f) (is_heli=%s)", hx, hy, hz, tostring(is_heli)))
                        blown = true
                        break
                    end
                end
            end
            if not blown then
                pcall(ViseHelpers.clear_area, px, py, pz + 75.0, 280.0, true)
                vise.log("[AI Engine] Cleared sky/helicopters above player (280m)")
            end
        end
    elseif act == "recruit_nearest_npc" then
        local ok_r = recruit_nearest_npc(args.armed ~= false, args.name)
        if not ok_r then
            spawn_npc_near_player({
                name = args.name or "Rico",
                role = "companion",
                behavior = "wander",
                armed = args.armed ~= false,
                distance = 3.5,
            })
        end
    elseif act == "spawn_companion" then
        -- Prefer instant 0ms recruitment of a live nearby NPC; fallback to async spawn if street is empty
        local ok_r = recruit_nearest_npc(args.armed ~= false, args.name)
        if not ok_r then
            spawn_npc_near_player({
                name = args.name or "Rico",
                role = "companion",
                behavior = args.behavior or "wander",
                armed = args.armed ~= false,
                distance = tonumber(args.distance) or 3.5,
            })
        end
    elseif act == "spawn_hostiles" then
        local count = math.clamp(math.floor(tonumber(args.count) or 3), 1, 5)
        local dist = math.clamp(tonumber(args.distance) or 32.0, 16.0, 70.0)
        local reward = math.clamp(math.floor(tonumber(args.reward) or (count * 20000)), 10000, 250000)
        last_mission_title = tostring(args.title or "Засада в Vice City")
        active_mission = {
            title = last_mission_title,
            total = count,
            killed = 0,
            reward = reward,
            active = true,
        }
        table.clear(active_hostiles)

        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            local ok_hd, hd = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEADING", "h->f32", ped)
            local heading = if ok_hd and type(hd) == "number" then hd else 0.0
            local ex, ey, approx_z = WorldNav.offset_from_heading(px, py, pz, heading, dist, 0.0)
            local ez = WorldNav.resolve_ground_z(ex, ey, approx_z, pz)

            pcall(function()
                blips:add_coord_blip(ex, ey, ez, {
                    color = WorldNav.COLORS.YELLOW,
                    scale = 1.2,
                    gps_slot = GPS_SLOT,
                    gps_color = WorldNav.COLORS.OBJECTIVE,
                })
                blips:add_radius_blip(ex, ey, ez, 22.0, { color = WorldNav.COLORS.RED })
            end)
            vise.log(string.format("[AI Engine] Contract '%s' (%d hostiles, +$%d) marked on GPS at (%.1f, %.1f, %.1f)", last_mission_title, count, reward, ex, ey, ez))
            show_hint("Новый контракт: " .. last_mission_title, string.format("Целей: %d · Награда: +$%d · Точка на GPS", count, reward), 6.5)
            push_phone_sms("director", string.format("Наводка: %s. %d вооружённых, точка на GPS. За работу +$%d.", last_mission_title, count, reward))

            for i = 1, count do
                local ang = (i / count) * math.pi * 2.0
                spawn_npc_near_player({
                    name = "Боевик #" .. tostring(i),
                    role = "hostile",
                    behavior = "combat_player",
                    armed = true,
                    x = ex + math.cos(ang) * 3.0,
                    y = ey + math.sin(ang) * 3.0,
                    z = ez + 0.5,
                })
            end
        end
    elseif act == "summon_squad" then
        local ped = get_player_ped()
        squad_mode = "follow"
        if ped then
            prune_dead_entries(active_companions)
            local px, py, pz = get_entity_coords(ped)
            local ok_hd, hd = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEADING", "h->f32", ped)
            local heading = if ok_hd and type(hd) == "number" then hd else 0.0
            for idx, c in ipairs(active_companions) do
                local tx, ty, tz = WorldNav.offset_from_heading(px, py, pz, heading, -2.0 - idx, (if idx % 2 == 1 then -1.5 else 1.5))
                pcall(ViseHelpers.teleport_entity, c.handle, tx, ty, tz + 0.5)
            end
            tick_squad_ai()
            vise.log("[AI Engine] Summoned " .. tostring(#active_companions) .. " bodyguards to player")
        end
    elseif act == "squad_hold" then
        squad_mode = "hold"
        for _, c in ipairs(active_companions) do
            if vise.native.handle_valid(c.handle) then
                pcall(ViseHelpers.clear_ped_tasks_immediately, c.handle)
            end
        end
        vise.log("[AI Engine] Squad holding position")
    elseif act == "autopilot_waypoint" then
        local ped = get_player_ped()
        local veh = Vehicle.current_vehicle()
        if ped and veh and Vehicle.is_valid_vehicle(veh) and ViseHelpers.is_waypoint_active() then
            local ok_wp, wx, wy, wz = ViseHelpers.get_waypoint_coords()
            if ok_wp then
                local speed = tonumber(args.speed_mps) or 28.0
                pcall(vise.native.call, "TASK::TASK_VEHICLE_DRIVE_TO_COORD", "h,h,v3,f32,i32,u32,i32,f32,f32->", ped, veh, wx, wy, wz, speed, 0, 0, 786603, 12.0, 1.0)
                vise.log(string.format("[AI Engine] Autopilot driving to waypoint (%.1f, %.1f)", wx, wy))
            end
        end
    elseif act == "autopilot_cruise" then
        local ped = get_player_ped()
        local veh = Vehicle.current_vehicle()
        if ped and veh and Vehicle.is_valid_vehicle(veh) then
            local speed = tonumber(args.speed_mps) or 22.0
            pcall(vise.native.call, "TASK::TASK_VEHICLE_DRIVE_WANDER", "h,h,f32,i32->", ped, veh, speed, 786603)
            vise.log("[AI Engine] Autopilot cruise started")
        end
    elseif act == "autopilot_stop" then
        local ped = get_player_ped()
        if ped then
            pcall(ViseHelpers.clear_ped_tasks_immediately, ped)
            vise.log("[AI Engine] Autopilot stopped")
        end
    elseif act == "enter_nearest_vehicle" then
        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            local ok_v, veh = pcall(vise.native.call, "VEHICLE::GET_CLOSEST_VEHICLE", "v3,f32,u32,i32->h", px, py, pz, 55.0, 0, 70)
            if ok_v and veh and vise.native.handle_valid(veh) then
                pcall(vise.native.call, "PED::SET_PED_INTO_VEHICLE", "h,h,i32->", ped, veh, -1)
                pcall(vise.native.call, "VEHICLE::SET_VEHICLE_ENGINE_ON", "h,b,b,b->", veh, true, true, false)
                vise.log("[AI Engine] Warped player into nearest street vehicle")
            else
                show_subtitle("[КОМАНДИР] Рядом в радиусе 55м нет машин!", 3500)
            end
        end
    elseif act == "emp_blast" then
        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            local my_veh = Vehicle.current_vehicle()
            pcall(World.trigger_lightning)
            local affected = 0
            for _, fl in ipairs({ 70, 127 }) do
                local ok_v, veh = pcall(vise.native.call, "VEHICLE::GET_CLOSEST_VEHICLE", "v3,f32,u32,i32->h", px, py, pz, 40.0, 0, fl)
                if ok_v and veh and vise.native.handle_valid(veh) and veh ~= my_veh then
                    local vx, vy, vz = get_entity_coords(veh)
                    local dx, dy = vx - px, vy - py
                    local len = math.max(math.sqrt(dx * dx + dy * dy), 1.0)
                    pcall(vise.native.call, "VEHICLE::SET_VEHICLE_ENGINE_ON", "h,b,b,b->", veh, false, true, true)
                    pcall(vise.native.call, "ENTITY::APPLY_FORCE_TO_ENTITY", "h,i32,v3,v3,i32,b,b,b,b,b->", veh, 1, (dx / len) * 18.0, (dy / len) * 18.0, 11.0, 0.0, 0.0, 0.0, 0, false, true, true, false, true)
                    affected += 1
                end
            end
            vise.log("[AI Engine] EMP blast launched/disabled vehicles: " .. tostring(affected))
        end
    elseif act == "phone_sms" then
        local who = tostring(args.contact or "director")
        local msg = tostring(args.text or "Точка на GPS. Будь на связи.")
        push_phone_sms(who, msg)
        show_hint("Входящее SMS", msg, 5.0)
        vise.log("[AI Engine] Sent in-game phone SMS via " .. who)
    elseif act == "incoming_call" then
        local who = tostring(args.contact or "director")
        local c = phone_contacts[who] or phone_contacts.director
        if c and type(c.call_incoming) == "function" then
            pcall(function() c:call_incoming() end)
            vise.log("[AI Engine] Triggered incoming phone call from " .. who)
        else
            show_hint("Входящий вызов", "Связной на линии...", 4.0)
        end
    elseif act == "check_balance" then
        local ped = get_player_ped()
        local cash_b = add_cash(0, "wallet") or 0
        local bank_b = add_cash(0, "bank") or 0
        local stash_b = add_cash(0, "stash") or 0
        local msg = string.format("Наличные: $%d | BuckMe: $%d | Тайник: $%d", cash_b, bank_b, stash_b)
        show_hint("Баланс счетов", msg, 6.5)
        show_subtitle("[БАЛАНС] " .. msg, 6500)
        vise.log("[AI Engine] Balance check: " .. msg)
    elseif act == "airstrike" then
        local ped = get_player_ped()
        if ped then
            local tx, ty, tz = get_entity_coords(ped)
            if ViseHelpers.is_waypoint_active() then
                local ok_wp, wx, wy, wz = ViseHelpers.get_waypoint_coords()
                if ok_wp then
                    tx, ty = wx, wy
                    tz = WorldNav.resolve_ground_z(wx, wy, wz + 50.0, wz)
                end
            elseif #active_hostiles > 0 and vise.native.handle_valid(active_hostiles[1].handle) then
                tx, ty, tz = get_entity_coords(active_hostiles[1].handle)
            else
                local ok_hd, hd = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEADING", "h->f32", ped)
                local heading = if ok_hd and type(hd) == "number" then hd else 0.0
                local ax, ay, az = WorldNav.offset_from_heading(tx, ty, tz, heading, 35.0, 0.0)
                tx, ty = ax, ay
                tz = WorldNav.resolve_ground_z(ax, ay, az + 20.0, tz)
            end
            pcall(World.trigger_lightning)
            for i = 1, 5 do
                local ang = (i / 5.0) * math.pi * 2.0
                local r = if i == 1 then 0.0 else 6.0
                pcall(vise.native.call, "FIRE::ADD_EXPLOSION", "v3,i32,f32,b,b,f32->", tx + math.cos(ang) * r, ty + math.sin(ang) * r, tz + 0.5, 2, 1.0, true, false, 1.2)
            end
            show_hint("Авиаудар нанесён", "Цель накрыта 5 залпами", 4.5)
            vise.log(string.format("[AI Engine] Tactical airstrike delivered at (%.1f, %.1f, %.1f)", tx, ty, tz))
        end
    elseif act == "skydive_launch" then
        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            pcall(ViseHelpers.teleport_entity, ped, px, py, pz + 180.0)
            show_hint("Скайдайв", "Высота +180м — скажи «парашют» или открой вручную!", 5.0)
            vise.log("[AI Engine] Launched player +180m for skydive")
        end
    elseif act == "bullet_time" then
        local on = args.enabled ~= false
        pcall(World.set_time_scale, if on then 0.28 else 1.0)
        if on then
            local ped = get_player_ped()
            if ped then
                pcall(ViseHelpers.set_entity_health, ped, 200)
                pcall(ViseHelpers.set_ped_armour_all_zones, ped, 100.0)
            end
            show_hint("Bullet-Time", "Тактическое замедление 0.28x активно", 4.0)
        end
        vise.log("[AI Engine] Bullet-time -> " .. tostring(on))
    elseif act == "visual_filter" then
        local preset = string.lower(tostring(args.preset or "clear"))
        if preset == "clear" or preset == "normal" or preset == "off" then
            pcall(vise.native.call, "GRAPHICS::CLEAR_TIMECYCLE_MODIFIER", "->")
            show_hint("Визуальный фильтр", "Обычная картинка восстановлена", 3.5)
        else
            local map: { [string]: string } = {
                neon = "MP_Arena_theme_night",
                night = "NG_filmic01",
                retro = "NG_filmic04",
                noir = "NG_blackout",
            }
            local mod_name = map[preset] or preset
            pcall(vise.native.call, "GRAPHICS::SET_TIMECYCLE_MODIFIER", "s->", mod_name)
            show_hint("Визуальный фильтр", "Активирован режим: " .. preset, 4.0)
        end
        vise.log("[AI Engine] Visual filter -> " .. preset)
    elseif act == "riot_mode" then
        local ped = get_player_ped()
        if ped then
            local px, py, pz = get_entity_coords(ped)
            local armed_cnt = 0
            for i = 1, 5 do
                local ang = (i / 5.0) * math.pi * 2.0
                local cand = query_closest_ped(px + math.cos(ang) * 14.0, py + math.sin(ang) * 14.0, pz, 25.0)
                if cand and cand ~= ped then
                    local is_comp = false
                    for _, comp in ipairs(active_companions) do
                        if comp.handle == cand then is_comp = true; break end
                    end
                    if not is_comp then
                        pcall(NpcDirector.give_loadout, cand, NpcDirector.LOADOUTS.POLICE_OFFICER)
                        pcall(vise.native.call, "TASK::TASK_COMBAT_HATED_TARGETS", "h,f32,i32->", cand, 50.0, 0)
                        armed_cnt += 1
                    end
                end
            end
            vise.log("[AI Engine] Riot mode triggered on nearby peds: " .. tostring(armed_cnt))
        end
    elseif act == "npc_behavior" then
        local beh = tostring(args.behavior or "wander")
        squad_mode = if beh == "attack" then "attack" elseif beh == "flee" then "hold" else "follow"
        local ped = get_player_ped()
        prune_dead_entries(active_companions)
        prune_dead_entries(active_hostiles)
        -- Pick a valid hostile target (never the player!)
        local target_hostile: string? = if #active_hostiles > 0 then active_hostiles[1].handle else nil
        if beh == "attack" and not target_hostile and ped then
            local px, py, pz = get_entity_coords(ped)
            local cand = query_closest_ped(px, py, pz, 40.0)
            if cand and cand ~= ped then
                local is_comp = false
                for _, comp in ipairs(active_companions) do
                    if comp.handle == cand then is_comp = true; break end
                end
                if not is_comp then target_hostile = cand end
            end
        end
        for _, c in ipairs(active_companions) do
            if beh == "flee" then
                pcall(NpcDirector.set_flee_from_player, c.handle)
            elseif beh == "attack" and target_hostile then
                pcall(NpcDirector.set_combat_target, c.handle, target_hostile)
            else
                pcall(NpcDirector.set_ambient_wander, c.handle)
            end
        end
    elseif act == "clear_ai_npcs" then
        active_mission.active = false
        for _, c in ipairs(active_companions) do
            if c.recruited and vise.native.handle_valid(c.handle) then
                pcall(vise.native.call, "PED::REMOVE_PED_FROM_GROUP", "h->", c.handle)
                pcall(ViseHelpers.clear_ped_tasks_immediately, c.handle)
            end
        end
        pcall(function() cast:cleanup() end)
        pcall(function() blips:cleanup() end)
        table.clear(active_companions)
        table.clear(active_hostiles)
        last_mission_title = ""
        vise.log("[AI Engine] Cleared all AI NPCs, recruited group members & blips")
    end
end

vise.events.on("ai.action", function(payload)
    pcall(handle_action, payload)
end)

vise.on_tick(function(dt)
    cast:tick(dt)
    pcall(WorldNav.tick)
    if traffic_mode == "ghost" then
        pcall(ViseHelpers.apply_ghost_town_this_frame)
    elseif traffic_mode == "chaos" then
        pcall(ViseHelpers.apply_chaos_traffic_this_frame, 3.0)
    end
    squad_tick_accum += dt
    if squad_tick_accum >= 1.5 then
        squad_tick_accum = 0.0
        pcall(tick_squad_ai)
    end
    mission_tick_accum += dt
    if mission_tick_accum >= 0.75 then
        mission_tick_accum = 0.0
        pcall(tick_mission_progress)
    end
    last_emit += dt
    if last_emit >= EMIT_INTERVAL then
        last_emit = 0.0
        local ok, state = pcall(collect_state)
        if ok and state then
            pcall(vise.events.emit, "ai.state", state)
        end
    end
end)

vise.on_unload(function()
    active_mission.active = false
    local ped = get_player_ped()
    if ped then
        pcall(ViseHelpers.set_entity_invincible, ped, false)
        pcall(ViseHelpers.set_entity_visible, ped, true)
        pcall(ViseHelpers.set_entity_has_gravity, ped, true)
    end
    for _, c in ipairs(active_companions) do
        if c.recruited and vise.native.handle_valid(c.handle) then
            pcall(vise.native.call, "PED::REMOVE_PED_FROM_GROUP", "h->", c.handle)
        end
    end
    pcall(function() cast:cleanup() end)
    pcall(function() blips:cleanup() end)
    table.clear(active_companions)
    table.clear(active_hostiles)
end)

vise.log("[AI Engine] vicemind_world.luau v5.0 (62 verified RAGE 9 commands: PhoneComms SMS/calls + GameUI hints + squad + contracts + autopilot + airstrike + skydive) loaded!")
