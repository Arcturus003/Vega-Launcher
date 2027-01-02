"""Builds assets/vega-boost.jar (needs a JDK 17-23): python boost/build.py "C:/Program Files/Microsoft/jdk-21.../bin"

The jar is a Java agent the launcher adds when it starts Forge/NeoForge with many mods (launch_pipeline.boost_arguments).
Two methods of Java itself stop repeating work they already did. The game and its mods stay as they are, except with
"=unlock" (launch_pipeline.config_lock): then news of a changed config file waits until Forge has loaded all configs, see Unlock.java.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ASM = "jdk.internal.org.objectweb.asm"


def build(jdk_bin, jar_path):
    def run(tool, *args):
        subprocess.run([os.path.join(jdk_bin, tool), *args], check=True)

    with tempfile.TemporaryDirectory() as tmp:
        base, out, manifest = (os.path.join(tmp, n) for n in ("base", "out", "manifest.txt"))
        source = ("-Xlint:-options", "-source", "17", "-target", "17")
        run("javac", *source, "--patch-module", f"java.base={HERE}/java.base", "-d", base,
            f"{HERE}/java.base/sun/nio/fs/VegaFast.java")
        run("javac", *source, "--add-exports", f"java.base/{ASM}=ALL-UNNAMED", "--add-exports", f"java.base/{ASM}.tree=ALL-UNNAMED",
            "-d", out, *glob.glob(f"{HERE}/src/vega/*.java"))
        # Not as a .class: Forge turns every jar on the class path into a module, and sun.nio.fs belongs to Java's own.
        shutil.copy(os.path.join(base, "sun", "nio", "fs", "VegaFast.class"), os.path.join(out, "vega", "VegaFast.bin"))
        with open(manifest, "w", encoding="ascii") as f:
            f.write("Premain-Class: vega.Boost\nCan-Retransform-Classes: true\n")
        run("jar", "cfm", jar_path, manifest, "-C", out, ".")
        run("javac", "-d", tmp, *glob.glob(f"{HERE}/check/**/*.java", recursive=True))
        plain, boosted = (subprocess.run([os.path.join(jdk_bin, "java"), *agent, "-cp", tmp, "BoostCheck"], check=True,
                                         capture_output=True, text=True) for agent in ([], [f"-javaagent:{jar_path}", "-Dvega.boost.log=true"]))
        print("plain:", plain.stderr, "boosted:", boosted.stderr, sep="\n")
        if plain.stdout != boosted.stdout or boosted.stderr.count("[vega] faster") != 2:
            os.remove(jar_path)
            raise SystemExit("The agent changes a result or does not work on this JDK: no jar was made.")
        for option, want in (("", "hangs"), ("=unlock", "saved changed")):
            got = subprocess.run([os.path.join(jdk_bin, "java"), f"-javaagent:{jar_path}{option}", "-cp", tmp, "LockCheck"],
                                 check=True, capture_output=True, text=True).stdout
            if got != want:
                os.remove(jar_path)
                raise SystemExit(f"The agent{option} left {got!r} instead of {want!r}: no jar was made.")


if __name__ == "__main__":
    build(sys.argv[1], os.path.join(os.path.dirname(HERE), "assets", "vega-boost.jar"))
