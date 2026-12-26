package com.friend.ios.livepreview;

import android.content.Intent;
import android.os.ParcelFileDescriptor;
import android.speech.RecognizerIntent;
import org.junit.Test;
import static org.junit.Assert.assertEquals;

public class DeferredStartTest {
    @Test public void queuedIntentSurvivesOriginalPipeClosureAndLaterMarshalling() throws Exception {
        ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createPipe();
        Intent queued;
        try (ParcelFileDescriptor read = pipe[0];
             ParcelFileDescriptor.AutoCloseOutputStream out = new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])) {
            Intent start = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, read);
            queued = LivePreviewPolicy.INSTANCE.forDeferredStart(start);
            out.write(42);
        }
        // The framework sends the queued Intent only after binding to the service.
        Intent delivered = LivePreviewPolicy.INSTANCE.forDeferredStart(queued);
        ParcelFileDescriptor fd = delivered.getParcelableExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE);
        try (ParcelFileDescriptor.AutoCloseInputStream in = new ParcelFileDescriptor.AutoCloseInputStream(fd)) {
            assertEquals(42, in.read());
            assertEquals(-1, in.read());
        }
    }
}
