package dev.mcdev.agent;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import net.neoforged.bus.api.IEventBus;
import net.neoforged.bus.api.SubscribeEvent;
import net.neoforged.fml.ModList;
import net.neoforged.fml.common.Mod;
import net.neoforged.fml.loading.FMLEnvironment;
import net.neoforged.fml.loading.FMLLoader;
import net.neoforged.neoforge.common.NeoForge;
import net.neoforged.neoforge.event.server.ServerStartedEvent;
import net.neoforged.neoforge.event.server.ServerStoppedEvent;
import net.neoforged.neoforge.event.tick.ServerTickEvent;

/**
 * Общая точка входа (обе стороны). Поднимает HTTP и серверные маршруты; клиентские
 * добавляет {@code client.McAgentClient}. На выделенном сервере клиентских классов нет вовсе.
 */
@Mod(McAgent.MODID)
public class McAgent {
    public static final String MODID = "mcagent";

    /** Счётчик серверных тиков — по нему /server/wait ждёт «N тиков». */
    public static volatile long serverTicks;
    public static volatile boolean serverRunning;

    public McAgent(IEventBus modBus) {
        boolean client = FMLEnvironment.getDist().isClient();
        Agent.start(client ? "client" : "server", FMLLoader.getCurrent().getGameDir());
        NeoForge.EVENT_BUS.register(this);
        ServerRoutes.register();

        Agent.route("/ping", req -> {
            JsonObject o = new JsonObject();
            o.addProperty("ok", true);
            o.addProperty("id", Agent.ID);
            o.addProperty("label", Agent.LABEL);
            o.addProperty("side", Agent.side);
            o.addProperty("serverRunning", serverRunning);
            o.addProperty("serverTicks", serverTicks);
            return o;
        });
        Agent.route("/info", req -> {
            JsonObject o = new JsonObject();
            o.addProperty("id", Agent.ID);
            o.addProperty("label", Agent.LABEL);
            o.addProperty("side", Agent.side);
            o.addProperty("pid", ProcessHandle.current().pid());
            o.addProperty("gameDir", FMLLoader.getCurrent().getGameDir().toAbsolutePath().toString());
            JsonArray mods = new JsonArray();
            ModList.get().getMods().forEach(m -> mods.add(m.getModId() + " " + m.getVersion()));
            o.add("mods", mods);
            return o;
        });
    }

    @SubscribeEvent
    public void onServerTick(ServerTickEvent.Post e) {
        serverTicks++;
    }

    @SubscribeEvent
    public void onServerStarted(ServerStartedEvent e) {
        serverRunning = true;
        Agent.LOG.info("[mcagent] сервер запущен, маршруты /server/* доступны");
    }

    @SubscribeEvent
    public void onServerStopped(ServerStoppedEvent e) {
        serverRunning = false;
    }
}
