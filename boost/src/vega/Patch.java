package vega;

import java.io.InputStream;
import java.lang.instrument.*;
import java.lang.invoke.MethodHandles;
import java.security.ProtectionDomain;
import java.util.*;
import jdk.internal.org.objectweb.asm.*;
import jdk.internal.org.objectweb.asm.tree.*;
import static jdk.internal.org.objectweb.asm.Opcodes.*;

final class Patch implements ClassFileTransformer {
    private static final String FAST = "sun/nio/fs/VegaFast", RESOLVER = "java/lang/module/Resolver", FILES = "sun/nio/fs/WindowsNativeDispatcher";

    static void install(Instrumentation inst) throws Exception {
        Class<?> files = Class.forName(FILES.replace('/', '.'), false, null);
        try (InputStream in = Patch.class.getResourceAsStream("/vega/VegaFast.bin")) {
            MethodHandles.privateLookupIn(files, MethodHandles.lookup()).defineClass(in.readAllBytes());
        }
        Patch patch = new Patch();
        inst.addTransformer(patch, true);
        try {
            for (Class<?> c : List.of(files, Class.forName(RESOLVER.replace('/', '.'), false, null))) inst.retransformClasses(c);
        } finally {
            inst.removeTransformer(patch);
        }
    }

    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> c, ProtectionDomain d, byte[] code) {
        if (!RESOLVER.equals(name) && !FILES.equals(name)) return null;
        try {
            ClassNode node = new ClassNode();
            new ClassReader(code).accept(node, 0);
            for (MethodNode m : node.methods) {
                if (!(name.equals(RESOLVER) ? m.name.equals("makeGraph") && reads(m.instructions)
                        : m.name.equals("GetVolumePathName") && m.desc.equals("(Ljava/lang/String;)Ljava/lang/String;") && volume(m.instructions))) continue;
                ClassWriter w = new ClassWriter(ClassWriter.COMPUTE_MAXS);
                node.accept(w);
                if (Boolean.getBoolean("vega.boost.log")) System.err.println("[vega] faster: " + name + "." + m.name);
                return w.toByteArray();
            }
        } catch (Throwable t) {
            System.err.println("[vega] left alone: " + name + ": " + t);
        }
        return null;
    }

    private static boolean volume(InsnList code) {
        List<AbstractInsnNode> returns = new ArrayList<>();
        for (AbstractInsnNode n : code) if (n.getOpcode() == ARETURN) returns.add(n);
        if (returns.isEmpty()) return false;
        for (AbstractInsnNode r : returns) {
            InsnList tell = new InsnList();
            tell.add(new InsnNode(DUP)); tell.add(new VarInsnNode(ALOAD, 0)); tell.add(new InsnNode(SWAP));
            tell.add(new MethodInsnNode(INVOKESTATIC, FAST, "remember", "(Ljava/lang/String;Ljava/lang/String;)V", false));
            code.insertBefore(r, tell);
        }
        InsnList ask = new InsnList();
        LabelNode unknown = new LabelNode();
        ask.add(new VarInsnNode(ALOAD, 0));
        ask.add(new MethodInsnNode(INVOKESTATIC, FAST, "volume", "(Ljava/lang/String;)Ljava/lang/String;", false));
        ask.add(new InsnNode(DUP)); ask.add(new JumpInsnNode(IFNULL, unknown)); ask.add(new InsnNode(ARETURN));
        ask.add(unknown); ask.add(new FrameNode(F_SAME1, 0, null, 1, new Object[]{"java/lang/String"})); ask.add(new InsnNode(POP));
        code.insert(ask);
        return true;
    }

    /** for (Set m1Reads : g1.values()) for (m2 : m1Reads) { g2.get(m2) ... } -> for (Set m1Reads : VegaFast.reads(g1, g2)) ... */
    private static boolean reads(InsnList code) {
        MethodInsnNode values = null;
        for (AbstractInsnNode n : code)
            if (calls(n, "java/util/Map", "values") && n.getPrevious().getOpcode() == ALOAD) {
                if (values != null) return false;
                values = (MethodInsnNode) n;
            }
        if (values == null || !calls(values.getNext(), "java/util/Collection", "iterator")) return false;
        for (AbstractInsnNode n = values.getNext(); n != null; n = n.getNext())
            if (calls(n, "java/util/Map", "get")) {
                AbstractInsnNode g2 = n.getPrevious().getPrevious();
                if (n.getPrevious().getOpcode() != ALOAD || g2.getOpcode() != ALOAD) return false;
                code.insertBefore(values, new VarInsnNode(ALOAD, ((VarInsnNode) g2).var));
                code.set(values, new MethodInsnNode(INVOKESTATIC, FAST, "reads", "(Ljava/util/Map;Ljava/util/Map;)Ljava/util/Collection;", false));
                return true;
            }
        return false;
    }

    private static boolean calls(AbstractInsnNode n, String owner, String name) {
        return n instanceof MethodInsnNode m && m.owner.equals(owner) && m.name.equals(name);
    }
}
