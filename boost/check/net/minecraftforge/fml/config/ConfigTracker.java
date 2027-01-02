package net.minecraftforge.fml.config;

import java.util.*;

/** Stands in for Forge's class in LockCheck: it holds the list while it loads the configs in it. */
public class ConfigTracker {
    public static final ConfigTracker INSTANCE = new ConfigTracker();
    private final Map<String, Set<ModConfig>> configSets = new LinkedHashMap<>();

    public ConfigTracker() {
        for (String type : List.of("CLIENT", "COMMON")) configSets.put(type, Collections.synchronizedSet(new LinkedHashSet<>()));
    }

    public Map<String, Set<ModConfig>> configSets() { return configSets; }
}
