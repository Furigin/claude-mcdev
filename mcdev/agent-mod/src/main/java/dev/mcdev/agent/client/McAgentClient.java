package dev.mcdev.agent.client;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.mojang.blaze3d.pipeline.RenderTarget;

import dev.mcdev.agent.Agent;
import dev.mcdev.agent.McAgent;
import net.minecraft.client.KeyMapping;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.components.AbstractWidget;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.components.events.ContainerEventHandler;
import net.minecraft.client.gui.components.events.GuiEventListener;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.gui.screens.inventory.AbstractContainerScreen;
import net.minecraft.client.input.CharacterEvent;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.client.input.MouseButtonInfo;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.world.inventory.Slot;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.phys.Vec3;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.bus.api.SubscribeEvent;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.client.event.ClientChatReceivedEvent;
import net.neoforged.neoforge.client.event.ClientTickEvent;
import net.neoforged.neoforge.client.event.RenderFrameEvent;
import net.neoforged.neoforge.common.NeoForge;

/**
 * Клиентские маршруты /client/*: что видит игрок и управление «руками».
 *
 * Ввод эмулируется так же, как это делали автопрогоны модов: зажатие KeyMapping на N тиков,
 * прямой поворот игрока, клики по экрану через mouseClicked/mouseReleased. Последовательность
 * шагов исполняется в ClientTickEvent — ровно по тикам, как у живого игрока.
 */
@Mod(value = McAgent.MODID, dist = Dist.CLIENT)
public class McAgentClient {
    static volatile long clientTicks;
    static volatile long frames;

    /** Последние сообщения чата/панели — чтобы проверять ответы сервера и модов. */
    private static final Deque<JsonObject> CHAT = new ArrayDeque<>();
    private static long chatSeq;

    /** Очередь шагов ввода; исполняется по одному шагу за тик (wait/зажатия тянутся дольше). */
    private static final Deque<Step> STEPS = new ArrayDeque<>();

    private record Step(JsonObject spec, CompletableFuture<JsonElement> done, JsonArray log) {
    }

    private static Step current;
    private static int currentLeft = -1;
    private static KeyMapping heldKey;
    /** Клавиши, зажатые шагом {"hold":...} до {"release":...}: Shift+ПКМ, бег с прыжком и т.п. */
    private static final java.util.Set<KeyMapping> HOLDS = new java.util.LinkedHashSet<>();

    public McAgentClient(IEventBus modBus) {
        NeoForge.EVENT_BUS.register(this);
        register();
    }

    private static Minecraft mc() {
        return Minecraft.getInstance();
    }

    // ------------------------------------------------------------------ события

    @SubscribeEvent
    public void onTick(ClientTickEvent.Post e) {
        clientTicks++;
        Minecraft mc = mc();
        // Автоматизация не должна вставать на паузу, если окно игры не в фокусе
        mc.options.pauseOnLostFocus = false;
        try {
            // Зажатые шагом hold держим каждый тик — ввод игры мог их сбросить
            for (KeyMapping km : HOLDS) km.setDown(true);
            runSteps(mc);
            recordTick(mc);
        } catch (Exception ex) {
            Agent.LOG.warn("[mcagent] шаг ввода", ex);
            if (current != null) {
                // done есть только у последнего шага пачки — у остальных null
                if (current.done() != null) {
                    current.done().completeExceptionally(ex);
                }
                current = null;
                releaseHeld();
                releaseHolds();
            }
        }
    }

    @SubscribeEvent
    public void onFrame(RenderFrameEvent.Post e) {
        frames++;
    }

    @SubscribeEvent
    public void onChat(ClientChatReceivedEvent e) {
        JsonObject o = new JsonObject();
        synchronized (CHAT) {
            o.addProperty("seq", ++chatSeq);
            o.addProperty("tick", clientTicks);
            o.addProperty("system", e.isSystem());
            if (e instanceof ClientChatReceivedEvent.System sys && sys.isOverlay()) {
                o.addProperty("overlay", true);
            }
            o.addProperty("text", e.getMessage().getString());
            CHAT.addLast(o);
            while (CHAT.size() > 300) {
                CHAT.removeFirst();
            }
        }
    }

    // ------------------------------------------------------------------ маршруты

    private static void register() {
        Agent.route("/client/state", req -> Agent.call(mc(), McAgentClient::state, 10_000));

        Agent.route("/client/chat", req -> {
            long since = Agent.num(req, "since", 0);
            JsonArray a = new JsonArray();
            synchronized (CHAT) {
                for (JsonObject o : CHAT) {
                    if (o.get("seq").getAsLong() > since) {
                        a.add(o);
                    }
                }
            }
            return a;
        });

        Agent.route("/client/screenshot", McAgentClient::screenshot);

        // Последовательность действий: [{"look":[yaw,pitch]}, {"key":"use","ticks":30}, {"wait":10}, ...]
        Agent.route("/client/input", req -> {
            JsonArray steps = req.has("steps") ? req.getAsJsonArray("steps") : new JsonArray();
            if (req.has("step")) {
                steps.add(req.get("step"));
            }
            CompletableFuture<JsonElement> done = new CompletableFuture<>();
            JsonArray log = new JsonArray();
            mc().execute(() -> {
                for (int i = 0; i < steps.size(); i++) {
                    STEPS.addLast(new Step(steps.get(i).getAsJsonObject(),
                            i == steps.size() - 1 ? done : null, log));
                }
                if (steps.isEmpty()) {
                    done.complete(log);
                }
            });
            return done.get(Agent.num(req, "timeout_ms", 120_000), TimeUnit.MILLISECONDS);
        });

        Agent.route("/client/screen", req -> Agent.call(mc(), () -> screen(Agent.bool(req, "all_slots", false)), 10_000));

        Agent.route("/client/click", req -> Agent.call(mc(), () -> click(req), 10_000));

        Agent.route("/client/type", req -> Agent.call(mc(), () -> {
            Screen s = requireScreen();
            String text = Agent.str(req, "text", "");
            text.codePoints().forEach(cp -> s.charTyped(new CharacterEvent(cp)));
            return state();
        }, 10_000));

        Agent.route("/client/key", req -> Agent.call(mc(), () -> {
            Screen s = mc().gui.screen();
            if (s == null) {
                // Без экрана клавиши идут в игру — для этого есть /client/input {"key": ...}
                JsonObject o = state();
                o.addProperty("note", "экран не открыт — нажатие не отправлено (игровые клавиши: mc_input)");
                return o;
            }
            int key = keyCode(Agent.str(req, "key", "escape"));
            s.keyPressed(new KeyEvent(key, 0, Agent.num(req, "modifiers", 0)));
            return state();
        }, 10_000));

        Agent.route("/client/wait", req -> {
            int ticks = Agent.num(req, "ticks", 20);
            long target = clientTicks + ticks;
            long deadline = System.currentTimeMillis() + Math.max(10_000, ticks * 200L);
            while (clientTicks < target) {
                if (System.currentTimeMillis() > deadline) {
                    throw new IllegalStateException("клиент не дотикал");
                }
                Thread.sleep(5);
            }
            JsonObject o = new JsonObject();
            o.addProperty("clientTicks", clientTicks);
            return o;
        });

        // Отправить команду «как игрок» (через сеть на сервер). Ответ ловится в /client/chat.
        Agent.route("/client/command", req -> {
            long before;
            synchronized (CHAT) {
                before = chatSeq;
            }
            String cmd = Agent.str(req, "command", "");
            Agent.call(mc(), () -> {
                LocalPlayer p = requirePlayer();
                p.connection.sendCommand(cmd.startsWith("/") ? cmd.substring(1) : cmd);
                return null;
            }, 10_000);
            Thread.sleep(Agent.num(req, "wait_ms", 500));
            JsonArray a = new JsonArray();
            synchronized (CHAT) {
                for (JsonObject o : CHAT) {
                    if (o.get("seq").getAsLong() > before) {
                        a.add(o.get("text"));
                    }
                }
            }
            JsonObject o = new JsonObject();
            o.addProperty("command", cmd);
            o.add("chat", a);
            return o;
        });

        // Серия кадров каждые N клиентских тиков (для GIF). steps — ввод, который стартует вместе с записью.
        Agent.route("/client/record", req -> {
            int frames = Math.max(1, Math.min(200, Agent.num(req, "frames", 12)));
            int every = Math.max(1, Agent.num(req, "every_ticks", 4));
            CompletableFuture<JsonObject> done = new CompletableFuture<>();
            Path dir = mc().gameDirectory.toPath().resolve("screenshots").resolve("mcagent")
                    .resolve("rec_" + System.currentTimeMillis()).toAbsolutePath().normalize();
            Files.createDirectories(dir);
            JsonArray steps = req.has("steps") ? req.getAsJsonArray("steps") : new JsonArray();
            boolean hideHud = Agent.bool(req, "hide_hud", false);
            int maxWidth = Agent.num(req, "max_width", 480);
            mc().execute(() -> {
                if (rec != null) {
                    done.completeExceptionally(new IllegalStateException("запись уже идёт"));
                    return;
                }
                JsonArray log = new JsonArray();
                for (int i = 0; i < steps.size(); i++) {
                    STEPS.addLast(new Step(steps.get(i).getAsJsonObject(), null, log));
                }
                Recording r = new Recording(frames, every, dir, maxWidth, done, hideHud, mc().gui.hud.isHidden());
                r.next = clientTicks + 1;
                if (hideHud) {
                    setHudHidden(mc(), true);
                }
                rec = r;
            });
            long timeout = frames * (long) every * 50L * 4 + 30_000;
            return done.get(timeout, TimeUnit.MILLISECONDS);
        });

        Agent.route("/client/stop", req -> {
            mc().execute(() -> mc().stop());
            JsonObject o = new JsonObject();
            o.addProperty("stopping", true);
            return o;
        });
    }

    // ------------------------------------------------------------------ состояние

    private static JsonObject state() {
        Minecraft mc = mc();
        JsonObject o = new JsonObject();
        o.addProperty("clientTicks", clientTicks);
        o.addProperty("fps", mc.getFps());
        o.addProperty("paused", mc.isPaused());
        o.addProperty("window", mc.getWindow().getWidth() + "x" + mc.getWindow().getHeight());
        o.addProperty("hudHidden", mc.gui.hud.isHidden());
        Screen s = mc.gui.screen();
        if (s != null) {
            o.addProperty("screen", s.getClass().getName());
            o.addProperty("screenTitle", s.getTitle().getString());
        }
        o.addProperty("inWorld", mc.level != null && mc.player != null);
        o.addProperty("singleplayer", mc.hasSingleplayerServer());
        LocalPlayer p = mc.player;
        if (p != null) {
            o.addProperty("name", p.getPlainTextName());
            o.addProperty("dim", p.level().dimension().identifier().toString());
            JsonArray pos = new JsonArray();
            pos.add(r(p.getX()));
            pos.add(r(p.getY()));
            pos.add(r(p.getZ()));
            o.add("pos", pos);
            o.addProperty("yaw", r(p.getYRot()));
            o.addProperty("pitch", r(p.getXRot()));
            o.addProperty("health", r(p.getHealth()));
            o.addProperty("food", p.getFoodData().getFoodLevel());
            if (mc.gameMode != null) {
                o.addProperty("gamemode", mc.gameMode.getPlayerMode().getName());
            }
            o.addProperty("selectedSlot", p.getInventory().getSelectedSlot());
            JsonArray hotbar = new JsonArray();
            for (int i = 0; i < 9; i++) {
                hotbar.add(itemStr(p.getInventory().getItem(i)));
            }
            o.add("hotbar", hotbar);
            o.addProperty("offhand", itemStr(p.getOffhandItem()));
            o.addProperty("usingItem", p.isUsingItem());
            if (mc.hitResult != null) {
                o.addProperty("crosshair", mc.hitResult.getType() + " @ " + fmt(mc.hitResult.getLocation()));
            }
        }
        return o;
    }

    private static JsonObject screen(boolean allSlots) {
        Minecraft mc = mc();
        Screen s = mc.gui.screen();
        JsonObject o = new JsonObject();
        if (s == null) {
            o.addProperty("screen", (String) null);
            return o;
        }
        o.addProperty("screen", s.getClass().getName());
        o.addProperty("title", s.getTitle().getString());
        o.addProperty("guiSize", mc.getWindow().getGuiScaledWidth() + "x" + mc.getWindow().getGuiScaledHeight());
        List<AbstractWidget> ws = widgets(s);
        JsonArray a = new JsonArray();
        for (int i = 0; i < ws.size(); i++) {
            AbstractWidget w = ws.get(i);
            JsonObject wo = new JsonObject();
            wo.addProperty("i", i);
            wo.addProperty("type", w.getClass().getSimpleName());
            wo.addProperty("text", w.getMessage().getString());
            if (w instanceof EditBox eb) {
                wo.addProperty("value", eb.getValue());
            }
            wo.addProperty("x", w.getX());
            wo.addProperty("y", w.getY());
            wo.addProperty("w", w.getWidth());
            wo.addProperty("h", w.getHeight());
            if (!w.active) {
                wo.addProperty("active", false);
            }
            if (!w.visible) {
                wo.addProperty("visible", false);
            }
            a.add(wo);
        }
        o.add("widgets", a);
        if (s instanceof AbstractContainerScreen<?> cs) {
            JsonArray slots = new JsonArray();
            List<Slot> list = cs.getMenu().slots;
            for (int i = 0; i < list.size(); i++) {
                Slot sl = list.get(i);
                ItemStack st = sl.getItem();
                if (st.isEmpty() && !allSlots) {
                    continue;
                }
                JsonObject so = new JsonObject();
                so.addProperty("slot", i);
                so.addProperty("item", itemStr(st));
                so.addProperty("x", cs.getLeftPos() + sl.x + 8);
                so.addProperty("y", cs.getTopPos() + sl.y + 8);
                slots.add(so);
            }
            o.add("slots", slots);
            o.addProperty("slotCount", list.size());
            o.addProperty("carried", itemStr(cs.getMenu().getCarried()));
        }
        return o;
    }

    private static List<AbstractWidget> widgets(ContainerEventHandler root) {
        List<AbstractWidget> out = new ArrayList<>();
        collect(root, out);
        return out;
    }

    private static void collect(ContainerEventHandler c, List<AbstractWidget> out) {
        for (GuiEventListener l : c.children()) {
            if (l instanceof AbstractWidget w) {
                out.add(w);
            }
            if (l instanceof ContainerEventHandler inner && inner != c) {
                collect(inner, out);
            }
        }
    }

    // ------------------------------------------------------------------ клики

    private static JsonObject click(JsonObject req) {
        Minecraft mc = mc();
        Screen s = requireScreen();
        double x;
        double y;
        String what;
        if (req.has("text") || req.has("widget")) {
            List<AbstractWidget> ws = widgets(s);
            AbstractWidget target = null;
            if (req.has("widget")) {
                target = ws.get(Agent.num(req, "widget", 0));
            } else {
                String t = Agent.str(req, "text", "").toLowerCase(Locale.ROOT);
                for (AbstractWidget w : ws) {
                    if (w.visible && w.getMessage().getString().toLowerCase(Locale.ROOT).contains(t)) {
                        target = w;
                        break;
                    }
                }
            }
            if (target == null) {
                throw new IllegalArgumentException("виджет не найден; посмотрите /client/screen");
            }
            x = target.getX() + target.getWidth() / 2.0;
            y = target.getY() + target.getHeight() / 2.0;
            what = target.getClass().getSimpleName() + " «" + target.getMessage().getString() + "»";
        } else if (req.has("slot")) {
            if (!(s instanceof AbstractContainerScreen<?> cs)) {
                throw new IllegalArgumentException("экран не контейнер");
            }
            Slot sl = cs.getMenu().slots.get(Agent.num(req, "slot", 0));
            x = cs.getLeftPos() + sl.x + 8;
            y = cs.getTopPos() + sl.y + 8;
            what = "слот " + Agent.num(req, "slot", 0);
        } else {
            x = Agent.dbl(req, "x", 0);
            y = Agent.dbl(req, "y", 0);
            what = "точка";
        }
        int button = Agent.num(req, "button", 0);
        int mods = Agent.bool(req, "shift", false) ? 1 : 0;
        MouseButtonEvent ev = new MouseButtonEvent(x, y, new MouseButtonInfo(button, mods));
        boolean handled = s.mouseClicked(ev, false);
        s.mouseReleased(ev);
        JsonObject o = new JsonObject();
        o.addProperty("clicked", what);
        o.addProperty("x", x);
        o.addProperty("y", y);
        o.addProperty("handled", handled);
        Screen after = mc.gui.screen();
        o.addProperty("screenAfter", after == null ? null : after.getClass().getName());
        return o;
    }

    // ------------------------------------------------------------------ скриншот

    private static JsonElement screenshot(JsonObject req) throws Exception {
        Minecraft mc = mc();
        boolean hideHud = Agent.bool(req, "hide_hud", false);
        int maxWidth = Agent.num(req, "max_width", 0);
        boolean wasHidden = Agent.call(mc, () -> {
            boolean was = mc.gui.hud.isHidden();
            if (hideHud) {
                setHudHidden(mc, true);
            }
            return was;
        }, 10_000);
        // Screenshot берёт УЖЕ нарисованный кадр: ждём пару новых кадров после изменений
        long f0 = frames;
        long deadline = System.currentTimeMillis() + 5_000;
        while (frames < f0 + 2 && System.currentTimeMillis() < deadline) {
            Thread.sleep(5);
        }
        CompletableFuture<JsonObject> done = new CompletableFuture<>();
        Path dir = mc.gameDirectory.toPath().resolve("screenshots").resolve("mcagent");
        Files.createDirectories(dir);
        String name = Agent.str(req, "name", "shot_" + System.currentTimeMillis());
        Path file = dir.resolve(name.endsWith(".png") ? name : name + ".png");
        mc.execute(() -> {
            try {
                RenderTarget target = mc.gameRenderer.mainRenderTarget();
                int factor = downscale(target.width, target.height, maxWidth);
                Screenshot.takeScreenshot(target, factor, image -> {
                    try (image) {
                        image.writeToFile(file);
                        JsonObject o = new JsonObject();
                        o.addProperty("path", file.toAbsolutePath().normalize().toString());
                        o.addProperty("width", image.getWidth());
                        o.addProperty("height", image.getHeight());
                        done.complete(o);
                    } catch (Exception ex) {
                        done.completeExceptionally(ex);
                    }
                });
            } catch (Exception ex) {
                done.completeExceptionally(ex);
            } finally {
                if (hideHud) {
                    setHudHidden(mc, wasHidden);
                }
            }
        });
        JsonObject o = done.get(15, TimeUnit.SECONDS);
        o.add("state", Agent.call(mc, McAgentClient::state, 10_000));
        return o;
    }

    // ------------------------------------------------------------------ запись кадров

    private static final class Recording {
        final int frames;
        final int every;
        final Path dir;
        final int maxWidth;
        final CompletableFuture<JsonObject> done;
        final boolean hideHud;
        final boolean wasHidden;
        final JsonArray files = new JsonArray();
        final java.util.concurrent.atomic.AtomicInteger written = new java.util.concurrent.atomic.AtomicInteger();
        long next;
        int taken;
        final long startTick = clientTicks;

        Recording(int frames, int every, Path dir, int maxWidth, CompletableFuture<JsonObject> done,
                  boolean hideHud, boolean wasHidden) {
            this.frames = frames;
            this.every = every;
            this.dir = dir;
            this.maxWidth = maxWidth;
            this.done = done;
            this.hideHud = hideHud;
            this.wasHidden = wasHidden;
        }
    }

    private static Recording rec;

    /** Снимок по расписанию. Кадр берётся из уже нарисованного буфера — копия с GPU асинхронная. */
    private static void recordTick(Minecraft mc) {
        Recording r = rec;
        if (r == null || r.taken >= r.frames || clientTicks < r.next) {
            return;
        }
        r.next = clientTicks + r.every;
        int index = r.taken++;
        Path file = r.dir.resolve(String.format("f%03d.png", index));
        synchronized (r.files) {
            r.files.add(file.toString());
        }
        RenderTarget target = mc.gameRenderer.mainRenderTarget();
        int factor = downscale(target.width, target.height, r.maxWidth);
        Screenshot.takeScreenshot(target, factor, image -> {
            try (image) {
                image.writeToFile(file);
            } catch (Exception ex) {
                Agent.LOG.warn("[mcagent] кадр записи", ex);
            }
            if (r.written.incrementAndGet() == r.frames) {
                mc.execute(() -> {
                    if (r.hideHud) {
                        setHudHidden(mc, r.wasHidden);
                    }
                    rec = null;
                    JsonObject o = new JsonObject();
                    o.add("frames", r.files);
                    o.addProperty("every_ticks", r.every);
                    o.addProperty("dir", r.dir.toString());
                    o.addProperty("ticks", clientTicks - r.startTick);
                    r.done.complete(o);
                });
            }
        });
    }

    /** Целый делитель, при котором ширина ≤ maxWidth и обе стороны делятся нацело. */
    private static int downscale(int w, int h, int maxWidth) {
        if (maxWidth <= 0 || w <= maxWidth) {
            return 1;
        }
        for (int f = (int) Math.ceil(w / (double) maxWidth); f <= 8; f++) {
            if (w % f == 0 && h % f == 0) {
                return f;
            }
        }
        return 1;
    }

    // ------------------------------------------------------------------ шаги ввода

    private static void runSteps(Minecraft mc) {
        if (current == null) {
            current = STEPS.pollFirst();
            currentLeft = -1;
            if (current == null) {
                return;
            }
        }
        JsonObject sp = current.spec();
        LocalPlayer p = mc.player;
        boolean finished = true;

        if (sp.has("wait")) {
            if (currentLeft < 0) {
                currentLeft = Agent.num(sp, "wait", 1);
            }
            finished = --currentLeft <= 0;
        } else if (sp.has("key")) {
            KeyMapping km = key(mc, Agent.str(sp, "key", ""));
            int ticks = Agent.num(sp, "ticks", 0);
            if (ticks <= 0) {
                // Одиночное нажатие: как клик мышью/клавишей
                KeyMapping.click(km.getKey());
            } else {
                if (currentLeft < 0) {
                    currentLeft = ticks;
                    heldKey = km;
                    km.setDown(true);
                }
                if (--currentLeft <= 0) {
                    releaseHeld();
                } else {
                    km.setDown(true);
                    finished = false;
                }
            }
        } else if (sp.has("hold")) {
            KeyMapping km = key(mc, Agent.str(sp, "hold", ""));
            km.setDown(true);
            HOLDS.add(km);
        } else if (sp.has("release")) {
            String name = Agent.str(sp, "release", "all");
            if (name.equals("all")) {
                releaseHolds();
            } else {
                KeyMapping km = key(mc, name);
                km.setDown(false);
                HOLDS.remove(km);
            }
        } else if (sp.has("look")) {
            JsonArray a = sp.getAsJsonArray("look");
            look(requirePlayer(), a.get(0).getAsFloat(), a.get(1).getAsFloat());
        } else if (sp.has("lookAt")) {
            JsonArray a = sp.getAsJsonArray("lookAt");
            LocalPlayer pl = requirePlayer();
            Vec3 eye = pl.getEyePosition();
            double dx = a.get(0).getAsDouble() - eye.x;
            double dy = a.get(1).getAsDouble() - eye.y;
            double dz = a.get(2).getAsDouble() - eye.z;
            float yaw = (float) (Math.toDegrees(Math.atan2(dz, dx)) - 90.0);
            float pitch = (float) -Math.toDegrees(Math.atan2(dy, Math.sqrt(dx * dx + dz * dz)));
            look(pl, yaw, pitch);
        } else if (sp.has("hotbar")) {
            requirePlayer().getInventory().setSelectedSlot(Agent.num(sp, "hotbar", 0));
        } else if (sp.has("chat")) {
            requirePlayer().connection.sendChat(Agent.str(sp, "chat", ""));
        } else if (sp.has("command")) {
            String c = Agent.str(sp, "command", "");
            requirePlayer().connection.sendCommand(c.startsWith("/") ? c.substring(1) : c);
        } else if (sp.has("screen")) {
            if ("close".equals(Agent.str(sp, "screen", ""))) {
                mc.gui.setScreen(null);
            }
        } else if (sp.has("hud")) {
            setHudHidden(mc, !Agent.bool(sp, "hud", true));
        } else if (sp.has("reload")) {
            // F3+T: перечитать ресурспаки (модели/текстуры после processResources)
            mc.reloadResourcePacks();
        } else if (sp.has("view")) {
            // Камера: first | back (F5) | front (F5 дважды)
            String v = Agent.str(sp, "view", "first");
            mc.options.setCameraType(switch (v) {
                case "back", "third" -> net.minecraft.client.CameraType.THIRD_PERSON_BACK;
                case "front" -> net.minecraft.client.CameraType.THIRD_PERSON_FRONT;
                default -> net.minecraft.client.CameraType.FIRST_PERSON;
            });
        } else {
            throw new IllegalArgumentException("непонятный шаг: " + sp);
        }

        if (finished) {
            current.log().add(sp.toString() + " @" + clientTicks + (p == null ? "" : " pos=" + fmt(p.position())));
            if (current.done() != null) {
                current.done().complete(current.log());
            }
            current = null;
        }
    }

    /** В 26.2 флага hideGui в Options нет: F1 переключает {@code gui.hud} (toggle). */
    private static void setHudHidden(Minecraft mc, boolean hidden) {
        if (mc.gui.hud.isHidden() != hidden) {
            mc.gui.hud.toggle();
        }
    }

    private static void releaseHeld() {
        if (heldKey != null) {
            heldKey.setDown(false);
            heldKey = null;
        }
    }

    private static void releaseHolds() {
        for (KeyMapping km : HOLDS) km.setDown(false);
        HOLDS.clear();
    }

    private static void look(LocalPlayer p, float yaw, float pitch) {
        p.setYRot(yaw);
        p.setXRot(pitch);
        p.yRotO = yaw;
        p.xRotO = pitch;
        p.setYHeadRot(yaw);
    }

    private static KeyMapping key(Minecraft mc, String name) {
        return switch (name.toLowerCase(Locale.ROOT)) {
            case "use", "rmb" -> mc.options.keyUse;
            case "attack", "lmb" -> mc.options.keyAttack;
            case "forward", "w" -> mc.options.keyUp;
            case "back", "s" -> mc.options.keyDown;
            case "left", "a" -> mc.options.keyLeft;
            case "right", "d" -> mc.options.keyRight;
            case "jump", "space" -> mc.options.keyJump;
            case "sneak", "shift" -> mc.options.keyShift;
            case "sprint" -> mc.options.keySprint;
            case "inventory", "e" -> mc.options.keyInventory;
            case "drop", "q" -> mc.options.keyDrop;
            case "swap", "f" -> mc.options.keySwapOffhand;
            default -> {
                // Любой бинд по имени перевода: «key.mymod.open»
                for (KeyMapping k : mc.options.keyMappings) {
                    if (k.getName().equalsIgnoreCase(name)) {
                        yield k;
                    }
                }
                throw new IllegalArgumentException("нет клавиши " + name);
            }
        };
    }

    private static int keyCode(String k) {
        return switch (k.toLowerCase(Locale.ROOT)) {
            case "escape", "esc" -> 256;
            case "enter", "return" -> 257;
            case "tab" -> 258;
            case "backspace" -> 259;
            case "delete" -> 261;
            case "right" -> 262;
            case "left" -> 263;
            case "down" -> 264;
            case "up" -> 265;
            default -> k.length() == 1 ? Character.toUpperCase(k.charAt(0)) : Integer.parseInt(k);
        };
    }

    // ------------------------------------------------------------------ мелочи

    private static Screen requireScreen() {
        Screen s = mc().gui.screen();
        if (s == null) {
            throw new IllegalStateException("экран не открыт");
        }
        return s;
    }

    private static LocalPlayer requirePlayer() {
        LocalPlayer p = mc().player;
        if (p == null) {
            throw new IllegalStateException("игрок не в мире");
        }
        return p;
    }

    private static String itemStr(ItemStack st) {
        if (st.isEmpty()) {
            return "";
        }
        return BuiltInRegistries.ITEM.getKey(st.getItem()) + (st.getCount() > 1 ? " x" + st.getCount() : "");
    }

    private static double r(double d) {
        return Math.round(d * 100.0) / 100.0;
    }

    private static String fmt(Vec3 v) {
        return r(v.x) + "," + r(v.y) + "," + r(v.z);
    }
}
