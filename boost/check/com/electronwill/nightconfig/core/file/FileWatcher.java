package com.electronwill.nightconfig.core.file;

/** Stands in for Night Config's class in LockCheck: tells a handler that its file changed. */
public class FileWatcher {
    static class WatcherThread extends Thread {
        private final Runnable changeHandler;
        WatcherThread(Runnable handler) { changeHandler = handler; }
        @Override public void run() { changeHandler.run(); }
    }

    public static Thread thread(Runnable handler) { return new WatcherThread(handler); }
}
