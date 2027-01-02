package vega;

import java.lang.instrument.ClassFileTransformer;
import java.lang.reflect.Field;
import java.security.ProtectionDomain;
import java.util.*;
import java.util.function.Consumer;
import jdk.internal.org.objectweb.asm.*;
import jdk.internal.org.objectweb.asm.tree.*;
import static jdk.internal.org.objectweb.asm.Opcodes.*;

/**
 * While mods load, Forge holds a config's locks and then needs its file. An old ModernFix, told that the file changed,
 * holds the file and then needs those locks: both wait forever. So the news of a change waits until Forge, which locks
 * the whole list of configs while it loads them, is through; nothing is lost or left out.
 */
public final class Unlock implements ClassFileTransformer {
    public static final Consumer<Runnable> CHANGE = handler -> locked(configLists(handler).iterator(), handler);

    private static void locked(Iterator<?> lists, Runnable handler) {
        if (!lists.hasNext()) { handler.run(); return; }
        synchronized (lists.next()) { locked(lists, handler); }
    }

    /** ConfigTracker.INSTANCE.configSets().values(); ModernFix's handler holds Forge's (or NightConfigFixes'), and that one a ModConfig. */
    private static Collection<?> configLists(Runnable handler) {
        try {
            for (Object o = handler, next = null; o != null; o = next, next = null)
                for (Field f : o.getClass().getDeclaredFields()) {
                    if (f.getType().getName().equals("net.minecraftforge.fml.config.ModConfig")) {
                        Class<?> tracker = Class.forName("net.minecraftforge.fml.config.ConfigTracker", true, f.getType().getClassLoader());
                        return ((Map<?, ?>) tracker.getMethod("configSets").invoke(tracker.getField("INSTANCE").get(null))).values();
                    }
                    if (f.getType() != Runnable.class) continue;
                    f.setAccessible(true);
                    next = f.get(o);
                }
        } catch (ReflectiveOperationException | RuntimeException e) {
            System.err.println("[vega] config lock: " + e);
        }
        return List.of();
    }

    /** handler.run() -> Unlock.CHANGE.accept(handler), found through the system class loader as Forge's modules do not see this class. */
    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> c, ProtectionDomain d, byte[] code) {
        if (!"com/electronwill/nightconfig/core/file/FileWatcher$WatcherThread".equals(name)) return null;
        try {
            ClassNode node = new ClassNode();
            new ClassReader(code).accept(node, 0);
            for (MethodNode m : node.methods)
                for (AbstractInsnNode n : m.instructions)
                    if (n instanceof MethodInsnNode call && call.owner.equals("java/lang/Runnable") && call.name.equals("run")) {
                        InsnList go = new InsnList();
                        go.add(new LdcInsnNode("vega.Unlock")); go.add(new InsnNode(ICONST_1));
                        go.add(new MethodInsnNode(INVOKESTATIC, "java/lang/ClassLoader", "getSystemClassLoader", "()Ljava/lang/ClassLoader;", false));
                        go.add(new MethodInsnNode(INVOKESTATIC, "java/lang/Class", "forName", "(Ljava/lang/String;ZLjava/lang/ClassLoader;)Ljava/lang/Class;", false));
                        go.add(new LdcInsnNode("CHANGE"));
                        go.add(new MethodInsnNode(INVOKEVIRTUAL, "java/lang/Class", "getField", "(Ljava/lang/String;)Ljava/lang/reflect/Field;", false));
                        go.add(new InsnNode(ACONST_NULL));
                        go.add(new MethodInsnNode(INVOKEVIRTUAL, "java/lang/reflect/Field", "get", "(Ljava/lang/Object;)Ljava/lang/Object;", false));
                        go.add(new TypeInsnNode(CHECKCAST, "java/util/function/Consumer")); go.add(new InsnNode(SWAP));
                        m.instructions.insertBefore(n, go);
                        m.instructions.set(n, new MethodInsnNode(INVOKEINTERFACE, "java/util/function/Consumer", "accept", "(Ljava/lang/Object;)V", true));
                        ClassWriter w = new ClassWriter(ClassWriter.COMPUTE_MAXS);
                        node.accept(w);
                        return w.toByteArray();
                    }
        } catch (Throwable t) {
            System.err.println("[vega] left alone: " + name + ": " + t);
        }
        return null;
    }
}
