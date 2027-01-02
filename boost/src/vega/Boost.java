package vega;

import java.lang.instrument.Instrumentation;
import java.util.*;

/** Shortens two repeated jobs of Java itself while hundreds of mods load; with "unlock" see Unlock. Anything unexpected: Java stays as it is. */
public final class Boost {
    public static void premain(String args, Instrumentation inst) {
        try {
            Set<Module> me = Set.of(Boost.class.getModule());
            inst.redefineModule(Object.class.getModule(), Set.of(),
                    Map.of("jdk.internal.org.objectweb.asm", me, "jdk.internal.org.objectweb.asm.tree", me),
                    Map.of("sun.nio.fs", me), Set.of(), Map.of());
            if ("unlock".equals(args)) inst.addTransformer(new Unlock());
            Patch.install(inst);
        } catch (Throwable t) {
            System.err.println("[vega] normal speed: " + t);
        }
    }
}
