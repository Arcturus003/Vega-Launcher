package sun.nio.fs;

import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/** Lives inside java.base, where the two patched methods can reach it. */
public final class VegaFast {
    private static final Map<String, String> VOLUME_OF_DIR = new ConcurrentHashMap<>();

    private static String dirOfJar(String file) {
        int i = file.lastIndexOf('\\');
        return i > 1 && file.regionMatches(true, file.length() - 4, ".jar", 0, 4) ? file.substring(0, i) : null;
    }

    /** The volume of a jar, when Windows already told it for a jar of the same folder; else null. */
    public static String volume(String file) {
        String dir = dirOfJar(file);
        return dir == null ? null : VOLUME_OF_DIR.get(dir);
    }

    public static void remember(String file, String volume) {
        String dir = dirOfJar(file);
        if (dir != null && volume != null) VOLUME_OF_DIR.put(dir, volume);
    }

    /**
     * Same result as the loop at the end of Resolver.makeGraph ("m1 reads m2, m2 requires transitive m3 => m1 reads m3",
     * until nothing changes), but a module that already reads everything is not compared with everything again.
     * Returns what is left for that loop: nothing.
     */
    @SuppressWarnings({"unchecked", "rawtypes"})
    public static Collection reads(Map reads, Map transitive) {
        Map<Object, Set<Object>> g1 = reads, g2 = transitive;
        try {
            Set<Object> reachable = new HashSet<>();
            for (Set<Object> s : g2.values()) reachable.addAll(s);
            for (Set<Object> mine : g1.values()) {
                int missing = 0;
                for (Object m : reachable) if (!mine.contains(m)) missing++;
                if (missing == 0) continue;
                ArrayDeque<Object> todo = new ArrayDeque<>(mine);
                for (Object m2; missing > 0 && (m2 = todo.poll()) != null; ) {
                    Set<Object> more = g2.get(m2);
                    if (more == null || more == mine) continue;
                    for (Object m3 : more) if (mine.add(m3)) { todo.add(m3); missing--; }
                }
            }
            return List.of();
        } catch (RuntimeException e) {
            return g1.values(); // the original loop finishes the work
        }
    }
}
