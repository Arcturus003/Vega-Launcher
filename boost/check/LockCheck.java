import com.electronwill.nightconfig.core.file.FileWatcher;
import net.minecraftforge.fml.config.*;

/** The two threads of a Forge start with an old ModernFix. Prints "hangs", or "saved changed" when both get through. */
public class LockCheck {
    record Forge(ModConfig config) implements Runnable {
        public void run() { synchronized (config.spec) { System.out.print("changed"); } }
    }

    record ModernFix(Runnable handler, Object file) implements Runnable {
        public void run() { synchronized (file) { sleep(600); handler.run(); } }
    }

    static void sleep(long ms) {
        try { Thread.sleep(ms); } catch (InterruptedException e) { throw new IllegalStateException(e); }
    }

    public static void main(String[] args) throws Exception {
        ModConfig config = new ModConfig();
        Object file = new Object();
        ConfigTracker.INSTANCE.configSets().get("COMMON").add(config);
        Thread loading = new Thread(() -> ConfigTracker.INSTANCE.configSets().get("COMMON").forEach(c -> {
            synchronized (c.spec) { sleep(600); synchronized (file) { System.out.print("saved "); } }
        }));
        Thread watcher = FileWatcher.thread(new ModernFix(new Forge(config), file));
        for (Thread t : new Thread[]{loading, watcher}) { t.setDaemon(true); t.start(); sleep(200); }
        for (Thread t : new Thread[]{loading, watcher}) t.join(3000);
        if (watcher.isAlive()) System.out.print("hangs");
    }
}
