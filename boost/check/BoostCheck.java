import java.io.File;
import java.lang.module.*;
import java.net.URI;
import java.nio.file.*;
import java.util.*;

/** Prints which module reads which for random module graphs, and what Java says about some files.
 *  build.py runs it with and without the agent: both must print exactly the same. */
public class BoostCheck {
    static ModuleFinder finder(List<ModuleDescriptor> modules) {
        Map<String, ModuleReference> byName = new LinkedHashMap<>();
        for (ModuleDescriptor d : modules)
            byName.put(d.name(), new ModuleReference(d, URI.create("x:" + d.name())) { public ModuleReader open() { return null; } });
        return new ModuleFinder() {
            public Optional<ModuleReference> find(String name) { return Optional.ofNullable(byName.get(name)); }
            public Set<ModuleReference> findAll() { return new LinkedHashSet<>(byName.values()); }
        };
    }

    static List<ModuleDescriptor> random(Random r, String prefix, int count, double automatic, List<String> older) {
        List<String> known = new ArrayList<>(older);
        List<ModuleDescriptor> all = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            String name = prefix + i;
            if (r.nextDouble() < automatic) {
                all.add(ModuleDescriptor.newAutomaticModule(name).packages(Set.of(name + ".a")).build());
            } else {
                var b = ModuleDescriptor.newModule(name).packages(Set.of(name + ".a")).exports(name + ".a");
                Set<String> used = new HashSet<>();
                for (int k = r.nextInt(5); k > 0 && !known.isEmpty(); k--) {
                    String other = known.get(r.nextInt(known.size()));
                    if (used.add(other)) b.requires(r.nextBoolean() ? Set.of(ModuleDescriptor.Requires.Modifier.TRANSITIVE) : Set.of(), other);
                }
                all.add(b.build());
            }
            known.add(name);
        }
        return all;
    }

    static List<String> names(List<ModuleDescriptor> l) { return l.stream().map(ModuleDescriptor::name).toList(); }

    static void print(Configuration c) {
        for (ResolvedModule m : c.modules().stream().sorted(Comparator.comparing(ResolvedModule::name)).toList())
            System.out.println(m.name() + " " + m.reads().stream().map(x -> x.name() + (x.configuration() == c)).sorted().toList().hashCode() + " " + m.reads().size());
    }

    public static void main(String[] args) throws Exception {
        Configuration boot = ModuleLayer.boot().configuration();
        for (int seed = 0; seed < 60; seed++) {
            Random r = new Random(seed);
            var lower = random(r, "a", 1 + r.nextInt(30), r.nextDouble(), List.of());
            var upper = random(r, "b", 1 + r.nextInt(60), seed % 3 == 0 ? 1 : r.nextDouble(), names(lower));
            Configuration c = boot.resolveAndBind(finder(lower), ModuleFinder.of(), names(lower));
            print(c);
            print(Configuration.resolveAndBind(finder(upper), List.of(c), ModuleFinder.of(), names(upper)));
        }
        var big = random(new Random(7), "mod", 300, 0.97, List.of());
        long start = System.nanoTime();
        print(boot.resolveAndBind(finder(big), ModuleFinder.of(), names(big)));
        System.err.printf("300 modules: %.2f s%n", (System.nanoTime() - start) / 1e9);

        Path dir = Files.createTempDirectory("boost");
        for (String name : List.of("a.jar", "b.JAR", "c.jar", "d.txt")) {
            Path p = Files.createFile(dir.resolve(name));
            File f = p.toFile();
            System.out.println(name + Files.isWritable(p) + f.setReadOnly() + Files.isWritable(p) + Files.getFileStore(p) + f.setWritable(true) + Files.isWritable(p));
            Files.delete(p);
            System.out.println(Files.isWritable(p));
        }
        Files.delete(dir);
    }
}
