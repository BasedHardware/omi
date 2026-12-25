package xyz.canardoux.TauEngine;

import static org.junit.Assert.*;

import android.app.Application;
import android.media.MediaPlayer;
import android.os.Looper;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, application = Application.class, manifest = Config.NONE)
public class FlautoPlayerMediaTest {
    static final class Player extends MediaPlayer {
        final CountDownLatch entered = new CountDownLatch(1);
        final CountDownLatch unblock = new CountDownLatch(1);
        final CountDownLatch done = new CountDownLatch(1);
        final AtomicInteger releases = new AtomicInteger();
        Thread stopThread, resetThread, releaseThread;
        boolean stopFails, resetFails, releaseFails;
        OnPreparedListener prepared;
        OnCompletionListener completion;
        OnErrorListener error;

        @Override public void setOnPreparedListener(OnPreparedListener listener) { prepared = listener; }
        @Override public void setOnCompletionListener(OnCompletionListener listener) { completion = listener; }
        @Override public void setOnErrorListener(OnErrorListener listener) { error = listener; }

        @Override public void stop() {
            stopThread = Thread.currentThread();
            if (stopFails) throw new IllegalStateException("not prepared");
        }

        @Override public void reset() {
            resetThread = Thread.currentThread();
            if (resetFails) throw new IllegalStateException("service unavailable");
        }

        @Override public void release() {
            releaseThread = Thread.currentThread();
            releases.incrementAndGet();
            entered.countDown();
            try {
                unblock.await(5, TimeUnit.SECONDS);
                if (releaseFails) throw new IllegalStateException("already released");
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            } finally {
                done.countDown();
            }
        }
    }

    @Test public void releaseCannotBlockMainOrTouchReplacement() throws Exception {
        Thread main = Looper.getMainLooper().getThread();
        assertSame(main, Thread.currentThread());
        FlautoPlayerMedia engine = new FlautoPlayerMedia(null);
        Player first = new Player();
        Player next = new Player();
        first.setOnPreparedListener(p -> fail("late start"));
        first.setOnCompletionListener(p -> fail("late completion"));
        first.setOnErrorListener((p, what, extra) -> false);
        engine.mediaPlayer = first;
        try {
            engine._stop();
            assertTrue(first.entered.await(2, TimeUnit.SECONDS));
            assertSame(main, first.stopThread);
            assertSame(main, first.resetThread);
            assertNotSame(main, first.releaseThread);
            assertEquals(1, first.done.getCount());
            assertNull(engine.mediaPlayer);
            assertNull(first.prepared);
            assertNull(first.completion);
            assertNull(first.error);
            engine._stop();
            engine.mediaPlayer = next;
        } finally {
            first.unblock.countDown();
            next.unblock.countDown();
        }
        assertTrue(first.done.await(2, TimeUnit.SECONDS));
        assertSame(next, engine.mediaPlayer);
        assertNull(next.stopThread);
        engine._stop();
        assertTrue(next.done.await(2, TimeUnit.SECONDS));
        assertEquals(1, first.releases.get());
        assertEquals(1, next.releases.get());
    }

    @Test public void stopDuringPrepareStillResetsAndReleasesOnce() throws Exception {
        FlautoPlayerMedia engine = new FlautoPlayerMedia(null);
        Player p = new Player();
        p.stopFails = true;
        p.unblock.countDown();
        engine.mediaPlayer = p;
        engine._stop();
        engine._stop();
        assertTrue(p.done.await(2, TimeUnit.SECONDS));
        assertSame(Thread.currentThread(), p.resetThread);
        assertNotSame(Thread.currentThread(), p.releaseThread);
        assertEquals(1, p.releases.get());
    }

    @Test public void releaseAfterResetFailureDoesNotBlockNextRelease() throws Exception {
        FlautoPlayerMedia engine = new FlautoPlayerMedia(null);
        Player first = new Player();
        first.resetFails = true;
        first.releaseFails = true;
        first.unblock.countDown();
        engine.mediaPlayer = first;
        engine._stop();
        Player second = new Player();
        second.unblock.countDown();
        engine.mediaPlayer = second;
        engine._stop();
        assertTrue(first.done.await(2, TimeUnit.SECONDS));
        assertNotSame(Thread.currentThread(), first.releaseThread);
        assertTrue(second.done.await(2, TimeUnit.SECONDS));
        assertEquals(1, second.releases.get());
    }

    @Test public void ifNeitherStopNorResetWorkedReleaseBeforeReturning() {
        FlautoPlayerMedia engine = new FlautoPlayerMedia(null);
        Player p = new Player();
        p.stopFails = p.resetFails = true;
        p.unblock.countDown();
        engine.mediaPlayer = p;
        engine._stop();
        assertSame(Thread.currentThread(), p.releaseThread);
        assertEquals(0, p.done.getCount());
        assertNull(engine.mediaPlayer);
    }
}
