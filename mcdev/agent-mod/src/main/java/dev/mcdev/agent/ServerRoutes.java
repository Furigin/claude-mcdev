package dev.mcdev.agent;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.stream.Collectors;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import net.minecraft.commands.CommandSource;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import net.neoforged.neoforge.server.ServerLifecycleHooks;

/**
 * Маршруты /server/* — работают на выделенном сервере И в клиенте с одиночным миром
 * (там это встроенный сервер). Всё чтение мира — через {@link Agent#call} на серверном потоке.
 */
final class ServerRoutes {
    private ServerRoutes() {
    }

    static MinecraftServer server() {
        MinecraftServer s = ServerLifecycleHooks.getCurrentServer();
        if (s == null || !McAgent.serverRunning) {
            throw new IllegalStateException("сервер не запущен (клиент в меню или мир ещё грузится)");
        }
        return s;
    }

    static void register() {
        // Выполнить команду и вернуть ВСЁ, что она ответила (успех и ошибки).
        // as=<ник> — от имени игрока (@s, позиция, поворот), но с правами консоли.
        Agent.route("/server/command", req -> {
            String cmd = Agent.str(req, "command", "");
            String as = Agent.str(req, "as", null);
            MinecraftServer s = server();
            return Agent.call(s, () -> runCommand(s, cmd, as), Agent.num(req, "timeout_ms", 30_000));
        });

        // Выполнить сразу несколько команд подряд в одном тике.
        Agent.route("/server/commands", req -> {
            MinecraftServer s = server();
            String as = Agent.str(req, "as", null);
            List<String> cmds = new ArrayList<>();
            req.getAsJsonArray("commands").forEach(e -> cmds.add(e.getAsString()));
            return Agent.call(s, () -> {
                JsonArray all = new JsonArray();
                for (String c : cmds) {
                    all.add(runCommand(s, c, as));
                }
                return all;
            }, 60_000);
        });

        Agent.route("/server/players", req -> {
            MinecraftServer s = server();
            return Agent.call(s, () -> {
                JsonArray a = new JsonArray();
                for (ServerPlayer p : s.getPlayerList().getPlayers()) {
                    a.add(player(p));
                }
                return a;
            }, 10_000);
        });

        // Сущности вокруг точки или игрока. Фильтр type — подстрока id («zombie», «mymod:»).
        Agent.route("/server/entities", req -> {
            MinecraftServer s = server();
            return Agent.call(s, () -> entities(s, req), 10_000);
        });

        // Блоки в кубоиде (до 32768 клеток): палитра + список непустых клеток.
        Agent.route("/server/blocks", req -> {
            MinecraftServer s = server();
            return Agent.call(s, () -> blocks(s, req), 20_000);
        });

        // Подождать N серверных тиков (удобно после команды: «дай миру отработать»).
        Agent.route("/server/wait", req -> {
            int ticks = Agent.num(req, "ticks", 20);
            long target = McAgent.serverTicks + ticks;
            long deadline = System.currentTimeMillis() + Agent.num(req, "timeout_ms", Math.max(10_000, ticks * 200));
            while (McAgent.serverTicks < target) {
                if (System.currentTimeMillis() > deadline) {
                    throw new IllegalStateException("сервер не дотикал: " + McAgent.serverTicks + "/" + target
                            + " (заморожен /tick freeze? пауза одиночной игры?)");
                }
                Thread.sleep(5);
            }
            JsonObject o = new JsonObject();
            o.addProperty("serverTicks", McAgent.serverTicks);
            return o;
        });

        Agent.route("/server/status", req -> {
            MinecraftServer s = server();
            return Agent.call(s, () -> {
                JsonObject o = new JsonObject();
                o.addProperty("ticks", s.getTickCount());
                o.addProperty("players", s.getPlayerList().getPlayerCount());
                o.addProperty("dedicated", s.isDedicatedServer());
                JsonArray levels = new JsonArray();
                for (ServerLevel l : s.getAllLevels()) {
                    JsonObject lo = new JsonObject();
                    lo.addProperty("dim", l.dimension().identifier().toString());
                    lo.addProperty("time", l.getGameTime());
                    lo.addProperty("raining", l.isRaining());
                    lo.addProperty("thundering", l.isThundering());
                    // Ловушка 26.2: level.players() бывает пуст после /tp на выделенном сервере —
                    // показываем оба счётчика, чтобы такое было видно сразу.
                    lo.addProperty("levelPlayers", l.players().size());
                    lo.addProperty("playersByList", s.getPlayerList().getPlayers().stream()
                            .filter(p -> p.level() == l).count());
                    levels.add(lo);
                }
                o.add("levels", levels);
                return o;
            }, 10_000);
        });
    }

    // ------------------------------------------------------------------ реализация

    static JsonObject runCommand(MinecraftServer s, String cmd, String as) {
        List<String> out = new ArrayList<>();
        CommandSource capture = new CommandSource() {
            @Override
            public void sendSystemMessage(Component message) {
                out.add(message.getString());
            }

            @Override
            public boolean acceptsSuccess() {
                return true;
            }

            @Override
            public boolean acceptsFailure() {
                return true;
            }

            @Override
            public boolean shouldInformAdmins() {
                return false;
            }
        };
        CommandSourceStack stack = s.createCommandSourceStack().withSource(capture);
        if (as != null && !as.isEmpty()) {
            ServerPlayer p = s.getPlayerList().getPlayerByName(as);
            if (p == null) {
                throw new IllegalArgumentException("игрок " + as + " не на сервере");
            }
            stack = stack.withEntity(p).withPosition(p.position()).withRotation(p.getRotationVector())
                    .withLevel((ServerLevel) p.level());
        }
        int[] result = {0};
        stack = stack.withCallback((success, value) -> result[0] = success ? Math.max(1, value) : 0);
        s.getCommands().performPrefixedCommand(stack, cmd);
        JsonObject o = new JsonObject();
        o.addProperty("command", cmd);
        o.addProperty("result", result[0]);
        o.add("output", Agent.GSON.toJsonTree(out));
        return o;
    }

    static ServerLevel level(MinecraftServer s, String dim) {
        if (dim == null || dim.isEmpty()) {
            return s.overworld();
        }
        if (!dim.contains(":")) {
            dim = "minecraft:" + dim;
        }
        ServerLevel l = s.getLevel(ResourceKey.create(Registries.DIMENSION, Identifier.parse(dim)));
        if (l == null) {
            throw new IllegalArgumentException("нет измерения " + dim);
        }
        return l;
    }

    static JsonObject player(ServerPlayer p) {
        JsonObject o = new JsonObject();
        o.addProperty("name", p.getPlainTextName());
        o.addProperty("uuid", p.getUUID().toString());
        o.addProperty("dim", p.level().dimension().identifier().toString());
        o.add("pos", vec(p.position()));
        o.addProperty("yaw", round(p.getYRot()));
        o.addProperty("pitch", round(p.getXRot()));
        o.addProperty("health", round(p.getHealth()));
        o.addProperty("maxHealth", round(p.getMaxHealth()));
        o.addProperty("food", p.getFoodData().getFoodLevel());
        o.addProperty("gamemode", p.gameMode().getName());
        o.addProperty("dead", p.isDeadOrDying());
        o.addProperty("onGround", p.onGround());
        o.add("mainhand", item(p.getMainHandItem()));
        o.add("offhand", item(p.getOffhandItem()));
        o.add("effects", effects(p));
        JsonArray tags = new JsonArray();
        p.entityTags().forEach(tags::add);
        o.add("tags", tags);
        return o;
    }

    static JsonArray entities(MinecraftServer s, JsonObject req) {
        ServerLevel level;
        Vec3 center;
        String near = Agent.str(req, "near", null);
        if (near != null) {
            ServerPlayer p = s.getPlayerList().getPlayerByName(near);
            if (p == null) {
                throw new IllegalArgumentException("игрок " + near + " не на сервере");
            }
            level = (ServerLevel) p.level();
            center = p.position();
        } else {
            level = level(s, Agent.str(req, "dim", null));
            center = new Vec3(Agent.dbl(req, "x", 0), Agent.dbl(req, "y", 64), Agent.dbl(req, "z", 0));
        }
        double r = Agent.dbl(req, "radius", 32);
        String type = Agent.str(req, "type", null);
        int limit = Agent.num(req, "limit", 50);
        boolean players = Agent.bool(req, "include_players", true);
        List<Entity> list = level.getEntities((Entity) null, new AABB(center, center).inflate(r), e -> {
            if (!players && e instanceof ServerPlayer) {
                return false;
            }
            if (e.position().distanceTo(center) > r) {
                return false;
            }
            return type == null || BuiltInRegistries.ENTITY_TYPE.getKey(e.getType()).toString()
                    .contains(type.toLowerCase(Locale.ROOT));
        });
        list.sort(Comparator.comparingDouble(e -> e.position().distanceTo(center)));
        JsonArray a = new JsonArray();
        for (Entity e : list.subList(0, Math.min(limit, list.size()))) {
            JsonObject o = new JsonObject();
            o.addProperty("type", BuiltInRegistries.ENTITY_TYPE.getKey(e.getType()).toString());
            o.addProperty("id", e.getId());
            o.addProperty("uuid", e.getUUID().toString());
            if (e.hasCustomName()) {
                o.addProperty("name", e.getCustomName().getString());
            }
            o.add("pos", vec(e.position()));
            o.addProperty("dist", round(e.position().distanceTo(center)));
            o.add("motion", vec(e.getDeltaMovement()));
            if (e instanceof LivingEntity le) {
                o.addProperty("health", round(le.getHealth()));
                o.addProperty("maxHealth", round(le.getMaxHealth()));
                o.add("effects", effects(le));
                if (!le.getMainHandItem().isEmpty()) {
                    o.add("mainhand", item(le.getMainHandItem()));
                }
            }
            if (!e.entityTags().isEmpty()) {
                JsonArray tags = new JsonArray();
                e.entityTags().forEach(tags::add);
                o.add("tags", tags);
            }
            if (e.isRemoved()) {
                o.addProperty("removed", true);
            }
            a.add(o);
        }
        return a;
    }

    static JsonObject blocks(MinecraftServer s, JsonObject req) {
        ServerLevel level = level(s, Agent.str(req, "dim", null));
        JsonArray from = req.getAsJsonArray("from");
        JsonArray to = req.has("to") ? req.getAsJsonArray("to") : from;
        int x0 = Math.min(from.get(0).getAsInt(), to.get(0).getAsInt());
        int y0 = Math.min(from.get(1).getAsInt(), to.get(1).getAsInt());
        int z0 = Math.min(from.get(2).getAsInt(), to.get(2).getAsInt());
        int x1 = Math.max(from.get(0).getAsInt(), to.get(0).getAsInt());
        int y1 = Math.max(from.get(1).getAsInt(), to.get(1).getAsInt());
        int z1 = Math.max(from.get(2).getAsInt(), to.get(2).getAsInt());
        long volume = (long) (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1);
        if (volume > 32768) {
            throw new IllegalArgumentException("слишком большой объём " + volume + " (> 32768)");
        }
        boolean air = Agent.bool(req, "include_air", false);
        Map<String, Integer> palette = new LinkedHashMap<>();
        JsonArray cells = new JsonArray();
        int unloaded = 0;
        BlockPos.MutableBlockPos pos = new BlockPos.MutableBlockPos();
        for (int y = y0; y <= y1; y++) {
            for (int z = z0; z <= z1; z++) {
                for (int x = x0; x <= x1; x++) {
                    pos.set(x, y, z);
                    if (!level.isLoaded(pos)) {
                        unloaded++;
                        continue;
                    }
                    BlockState st = level.getBlockState(pos);
                    if (st.isAir() && !air) {
                        continue;
                    }
                    String key = state(st);
                    Integer idx = palette.get(key);
                    if (idx == null) {
                        idx = palette.size();
                        palette.put(key, idx);
                    }
                    JsonArray c = new JsonArray();
                    c.add(x);
                    c.add(y);
                    c.add(z);
                    c.add(idx);
                    if (level.getBlockEntity(pos) != null) {
                        c.add("BE");
                    }
                    cells.add(c);
                }
            }
        }
        JsonObject o = new JsonObject();
        o.add("palette", Agent.GSON.toJsonTree(new ArrayList<>(palette.keySet())));
        o.add("cells", cells);
        o.addProperty("note", "cells: [x,y,z,индекс палитры(,\"BE\" если есть блок-сущность)]");
        if (unloaded > 0) {
            o.addProperty("unloaded", unloaded);
        }
        return o;
    }

    static String state(BlockState st) {
        String id = BuiltInRegistries.BLOCK.getKey(st.getBlock()).toString();
        String props = st.getValues().map(Object::toString).collect(Collectors.joining(","));
        return props.isEmpty() ? id : id + "[" + props + "]";
    }

    static JsonObject item(ItemStack st) {
        JsonObject o = new JsonObject();
        if (st.isEmpty()) {
            o.addProperty("id", "minecraft:air");
            return o;
        }
        o.addProperty("id", BuiltInRegistries.ITEM.getKey(st.getItem()).toString());
        o.addProperty("count", st.getCount());
        o.addProperty("name", st.getHoverName().getString());
        if (!st.getComponentsPatch().isEmpty()) {
            String patch = st.getComponentsPatch().toString();
            o.addProperty("components", patch.length() > 600 ? patch.substring(0, 600) + "…" : patch);
        }
        return o;
    }

    static JsonArray effects(LivingEntity e) {
        JsonArray a = new JsonArray();
        for (MobEffectInstance inst : e.getActiveEffects()) {
            a.add(inst.getEffect().getRegisteredName() + " " + (inst.getAmplifier() + 1) + " " + inst.getDuration() + "t");
        }
        return a;
    }

    static JsonArray vec(Vec3 v) {
        JsonArray a = new JsonArray();
        a.add(round(v.x));
        a.add(round(v.y));
        a.add(round(v.z));
        return a;
    }

    static double round(double d) {
        return Math.round(d * 100.0) / 100.0;
    }
}
