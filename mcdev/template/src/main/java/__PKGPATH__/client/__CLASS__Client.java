package __PACKAGE__.client;

import __PACKAGE__.__CLASS__;

import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;

/**
 * Клиентская точка входа: рендеры, слои HUD, клавиши, экраны.
 * На выделенном сервере этот класс не загружается вовсе (dist = CLIENT) —
 * поэтому ссылаться на клиентские классы из общего кода нельзя
 * (исключение — тело лямбды-обработчика пакета).
 */
@Mod(value = __CLASS__.MODID, dist = Dist.CLIENT)
public class __CLASS__Client {
    public __CLASS__Client(IEventBus modEventBus) {
    }
}
