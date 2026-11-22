package com.verna.remote;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

final class PcmRecorder {
    private static final int RATE = 16000;
    private static final int MAX_BYTES = RATE * 2 * 120;

    private final File file;
    private final AudioRecord input;
    private final CountDownLatch ended = new CountDownLatch(1);
    private volatile boolean stopping;
    private volatile IOException failure;

    @android.annotation.SuppressLint("MissingPermission")
    PcmRecorder(File file) throws IOException {
        this.file = file;
        int buffer = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        if (buffer <= 0) throw new IOException("Microfone indisponível.");
        input = new AudioRecord(MediaRecorder.AudioSource.MIC, RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, Math.max(buffer * 2, 4096));
        try {
            input.startRecording();
            if (input.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) throw new IOException("Microfone indisponível.");
        } catch (IOException | RuntimeException error) {
            input.release();
            throw error;
        }
        new Thread(this::write, "Verna microphone").start();
    }

    private void write() {
        try (RandomAccessFile output = new RandomAccessFile(file, "rw")) {
            output.seek(44);
            int size = 0;
            byte[] buffer = new byte[4096];
            while (!stopping && size < MAX_BYTES) {
                int count = input.read(buffer, 0, Math.min(buffer.length, MAX_BYTES - size));
                if (count < 0) throw new IOException("Falha ao ler o microfone.");
                output.write(buffer, 0, count);
                size += count;
            }
            output.seek(0);
            output.writeBytes("RIFF");
            output.writeInt(Integer.reverseBytes(36 + size));
            output.writeBytes("WAVEfmt ");
            output.writeInt(Integer.reverseBytes(16));
            output.writeShort(Short.reverseBytes((short) 1));
            output.writeShort(Short.reverseBytes((short) 1));
            output.writeInt(Integer.reverseBytes(RATE));
            output.writeInt(Integer.reverseBytes(RATE * 2));
            output.writeShort(Short.reverseBytes((short) 2));
            output.writeShort(Short.reverseBytes((short) 16));
            output.writeBytes("data");
            output.writeInt(Integer.reverseBytes(size));
        } catch (IOException error) {
            failure = error;
        } finally {
            try { input.stop(); } catch (IllegalStateException ignored) { }
            input.release();
            ended.countDown();
        }
    }

    void stop() { stopping = true; }

    File finish() throws Exception {
        stop();
        if (!ended.await(5, TimeUnit.SECONDS)) throw new IOException("O microfone não parou.");
        if (failure != null) throw failure;
        if (file.length() <= 44) throw new IOException("Nenhum áudio gravado.");
        return file;
    }
}
