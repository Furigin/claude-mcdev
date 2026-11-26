package __PACKAGE__;

import com.mojang.logging.LogUtils;

import net.minecraft.resources.Identifier;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.ModContainer;
import net.neoforged.fml.common.Mod;
import org.slf4j.Logger;

/**
 * Главный класс мода __MODNAME__ — общая точка входа (сервер и клиент).
 *
 * Игровая ЛОГИКА живёт здесь и в общих пакетах (решения принимает сервер);
 * всё, что рисует и слушает ввод, — в пакете client (грузится только на клиенте).
 */
@Mod(__CLASS__.MODID)
public class __CLASS__ {
    /** ID мода — одной константой, чтобы совпадал с modId в neoforge.mods.toml. */
    public static final String MODID = "__MODID__";

    public static final Logger LOGGER = LogUtils.getLogger();

    public __CLASS__(IEventBus modEventBus, ModContainer modContainer) {
        // Реестры (DeferredRegister) регистрировать здесь: XxxRegistry.REG.register(modEventBus);
        LOGGER.info("__MODNAME__: загружен");
    }

    /** Короткая обёртка для id в неймспейсе мода. */
    public static Identifier id(String path) {
        return Identifier.fromNamespaceAndPath(MODID, path);
    }
}
