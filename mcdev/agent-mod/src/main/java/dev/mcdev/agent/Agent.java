package dev.mcdev.agent;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.mojang.logging.LogUtils;
import org.slf4j.Logger;

/**
 * Ядро агента: крошечный HTTP-сервер на 127.0.0.1 + таблица маршрутов + реестр экземпляров.
 *
 * Зачем свой HTTP на голом ServerSocket, а не com.sun.net.httpserver: модуль jdk.httpserver
 * может не попасть в слой модулей NeoForge (зависит от способа запуска), а сокеты есть всегда.
 * Протокол нарочно минимальный: один запрос на соединение, тело — JSON, ответ — JSON.
 *
 * Реестр: при старте пишем %USERPROFILE%/.mcdev/instances/<id>.json (порт, сторона, папка
 * игры, pid). MCP-сервер плагина mcdev по этим файлам находит все запущенные игры.
 */
public final class Agent {
    public static final Logger LOG = LogUtils.getLogger();
    public static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();

    /** Обработчик маршрута: получает тело запроса (плюс параметры строки запроса), отдаёт JSON. */
    @FunctionalInterface
    public interface Handler {
        JsonElement handle(JsonObject req) throws Exception;
    }

    private static final Map<String, Handler> ROUTES = new ConcurrentHashMap<>();
    private static final ExecutorService POOL = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "mcagent-worker");
        t.setDaemon(true);
        return t;
    });

    /** Уникальный id экземпляра: задаёт MCP через -Dmcagent.id, иначе pid. */
    public static final String ID = System.getProperty("mcagent.id", "pid" + ProcessHandle.current().pid());
    /** Человеческая метка (ник клиента, «server»), тоже от MCP. */
    public static final String LABEL = System.getProperty("mcagent.label", "");

    public static volatile String side = "unknown";
    public static volatile int port = -1;
    private static volatile boolean started;

    private Agent() {
    }

    public static void route(String path, Handler h) {
        ROUTES.put(path, h);
    }

    /** Запуск HTTP. Повторный вызов ничего не делает. */
    public static synchronized void start(String sideName, Path gameDir) {
        side = sideName;
        if (started) {
            publish(gameDir);
            return;
        }
        started = true;
        int wanted = Integer.getInteger("mcagent.port", 0);
        try {
            // Строго IPv4: dev-запуск идёт с -Djava.net.preferIPv6Addresses=system, и getLoopbackAddress()
            // тогда даёт ::1 — клиенты, стучащиеся в 127.0.0.1, получают «connection refused».
            ServerSocket ss = new ServerSocket(wanted, 50, InetAddress.getByAddress(new byte[]{127, 0, 0, 1}));
            port = ss.getLocalPort();
            Thread t = new Thread(() -> acceptLoop(ss), "mcagent-http");
            t.setDaemon(true);
            t.start();
            LOG.info("[mcagent] HTTP на 127.0.0.1:{} (id={}, side={})", port, ID, side);
        } catch (IOException e) {
            LOG.error("[mcagent] не удалось открыть порт {}", wanted, e);
            return;
        }
        publish(gameDir);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            try {
                Files.deleteIfExists(registryFile());
            } catch (IOException ignored) {
            }
        }));
    }

    public static Path registryFile() {
        return Path.of(System.getProperty("user.home"), ".mcdev", "instances", ID + ".json");
    }

    private static void publish(Path gameDir) {
        if (port < 0) {
            return;
        }
        JsonObject o = new JsonObject();
        o.addProperty("id", ID);
        o.addProperty("label", LABEL);
        o.addProperty("side", side);
        o.addProperty("port", port);
        o.addProperty("pid", ProcessHandle.current().pid());
        o.addProperty("gameDir", gameDir.toAbsolutePath().toString());
        o.addProperty("started", System.currentTimeMillis());
        try {
            Path f = registryFile();
            Files.createDirectories(f.getParent());
            Files.writeString(f, GSON.toJson(o), StandardCharsets.UTF_8);
            // Копия в папке игры — чтобы найти порт, зная только проект
            Files.writeString(gameDir.resolve("mcagent.json"), GSON.toJson(o), StandardCharsets.UTF_8);
        } catch (IOException e) {
            LOG.warn("[mcagent] не записан реестр", e);
        }
    }

    // ------------------------------------------------------------------ игровой поток

    /**
     * Выполнить на игровом потоке и дождаться результата. Почти всё в Minecraft можно трогать
     * только с главного потока — HTTP-потоки агента сами мир не читают.
     */
    public static <T> T call(Executor loop, Callable<T> fn, long timeoutMs) throws Exception {
        if (loop == null) {
            // Запрос пришёл раньше, чем Minecraft создал игровой поток (идёт загрузка модов)
            throw new IllegalStateException("игра ещё загружается — игровой поток не создан");
        }
        CompletableFuture<T> f = new CompletableFuture<>();
        loop.execute(() -> {
            try {
                f.complete(fn.call());
            } catch (Throwable e) {
                f.completeExceptionally(e);
            }
        });
        try {
            return f.get(timeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            throw new IllegalStateException("игровой поток не ответил за " + timeoutMs
                    + " мс (игра зависла, на паузе или грузит мир)");
        } catch (java.util.concurrent.ExecutionException e) {
            Throwable c = e.getCause();
            if (c instanceof Exception ex) {
                throw ex;
            }
            throw new RuntimeException(c);
        }
    }

    // ------------------------------------------------------------------ HTTP

    private static void acceptLoop(ServerSocket ss) {
        while (true) {
            try {
                Socket s = ss.accept();
                POOL.submit(() -> serve(s));
            } catch (IOException e) {
                LOG.warn("[mcagent] accept", e);
            }
        }
    }

    private static void serve(Socket s) {
        try (s) {
            s.setSoTimeout(15_000);
            InputStream in = new BufferedInputStream(s.getInputStream());
            String requestLine = readLine(in);
            if (requestLine == null || requestLine.isEmpty()) {
                return;
            }
            int len = 0;
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int c = line.indexOf(':');
                if (c > 0 && line.substring(0, c).trim().equalsIgnoreCase("content-length")) {
                    len = Integer.parseInt(line.substring(c + 1).trim());
                }
            }
            byte[] body = in.readNBytes(len);
            // Ответ на запрос может занять минуты (ожидание тиков) — снимаем таймаут чтения
            s.setSoTimeout(0);

            String[] parts = requestLine.split(" ");
            String target = parts.length > 1 ? parts[1] : "/";
            String path = target;
            JsonObject req = new JsonObject();
            if (body.length > 0) {
                JsonElement el = JsonParser.parseString(new String(body, StandardCharsets.UTF_8));
                if (el.isJsonObject()) {
                    req = el.getAsJsonObject();
                }
            }
            int q = target.indexOf('?');
            if (q >= 0) {
                path = target.substring(0, q);
                for (String kv : target.substring(q + 1).split("&")) {
                    int e = kv.indexOf('=');
                    if (e > 0) {
                        req.addProperty(URLDecoder.decode(kv.substring(0, e), StandardCharsets.UTF_8),
                                URLDecoder.decode(kv.substring(e + 1), StandardCharsets.UTF_8));
                    }
                }
            }

            int code = 200;
            JsonElement res;
            Handler h = ROUTES.get(path);
            if (h == null) {
                code = 404;
                JsonObject err = new JsonObject();
                err.addProperty("error", "нет маршрута " + path);
                err.add("routes", GSON.toJsonTree(ROUTES.keySet().stream().sorted().toList()));
                res = err;
            } else {
                try {
                    res = h.handle(req);
                } catch (Exception e) {
                    code = 500;
                    JsonObject err = new JsonObject();
                    err.addProperty("error", e.getClass().getSimpleName() + ": " + e.getMessage());
                    res = err;
                    // Отказы по делу (нет экрана, игрок не в мире) — не ошибка игры, в лог без стека
                    if (e instanceof IllegalStateException || e instanceof IllegalArgumentException) {
                        LOG.debug("[mcagent] {}: {}", path, e.getMessage());
                    } else {
                        LOG.warn("[mcagent] {} упал", path, e);
                    }
                }
            }
            byte[] out = GSON.toJson(res).getBytes(StandardCharsets.UTF_8);
            OutputStream os = s.getOutputStream();
            os.write(("HTTP/1.1 " + code + (code == 200 ? " OK" : " ERR") + "\r\n"
                    + "Content-Type: application/json; charset=utf-8\r\n"
                    + "Content-Length: " + out.length + "\r\n"
                    + "Connection: close\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
            os.write(out);
            os.flush();
        } catch (Exception e) {
            LOG.debug("[mcagent] соединение", e);
        }
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') {
                break;
            }
            if (c != '\r') {
                b.write(c);
            }
        }
        if (c == -1 && b.size() == 0) {
            return null;
        }
        return b.toString(StandardCharsets.UTF_8);
    }

    // ------------------------------------------------------------------ мелочи для маршрутов

    public static String str(JsonObject o, String k, String def) {
        return o.has(k) && !o.get(k).isJsonNull() ? o.get(k).getAsString() : def;
    }

    public static int num(JsonObject o, String k, int def) {
        return o.has(k) && !o.get(k).isJsonNull() ? (int) Math.round(o.get(k).getAsDouble()) : def;
    }

    public static double dbl(JsonObject o, String k, double def) {
        return o.has(k) && !o.get(k).isJsonNull() ? o.get(k).getAsDouble() : def;
    }

    public static boolean bool(JsonObject o, String k, boolean def) {
        if (!o.has(k) || o.get(k).isJsonNull()) {
            return def;
        }
        JsonElement e = o.get(k);
        if (e.isJsonPrimitive() && e.getAsJsonPrimitive().isString()) {
            return e.getAsString().toLowerCase(Locale.ROOT).matches("true|1|yes|on");
        }
        return e.getAsBoolean();
    }
}
