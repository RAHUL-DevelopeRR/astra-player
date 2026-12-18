package dev.astra.offlineplayer;

import android.content.Context;
import android.media.*;
import android.net.Uri;
import java.io.*;
import java.nio.*;
import java.util.function.Consumer;
import org.json.*;
import org.vosk.Model;
import org.vosk.Recognizer;

final class Speech {
    static final class Cue {
        long start, end;
        String text;
    }

    private static void copy(Context context, String path, File target) throws IOException {
        String[] entries = context.getAssets().list(path);
        if (entries.length > 0) {
            if (!target.isDirectory() && !target.mkdirs()) throw new IOException("Model directory unavailable");
            for (String child : entries) copy(context, path + "/" + child, new File(target, child));
        } else {
            try (InputStream in = context.getAssets().open(path);
                 OutputStream out = new FileOutputStream(target)) {
                byte[] buffer = new byte[65536];
                int size;
                while ((size = in.read(buffer)) != -1) out.write(buffer, 0, size);
            }
        }
    }

    private static synchronized String modelPath(Context context) throws IOException {
        File dir = new File(context.getFilesDir(), "english-0.15");
        File ready = new File(dir, ".complete");
        if (!ready.exists()) {
            copy(context, "model", dir);
            ready.createNewFile();
        }
        return dir.getAbsolutePath();
    }

    private static void emit(String json, long offset, Consumer<Cue> show) throws JSONException {
        JSONArray words = new JSONObject(json).optJSONArray("result");
        if (words == null) return;
        Cue cue = null;
        for (int i = 0; i < words.length(); i++) {
            JSONObject item = words.getJSONObject(i);
            long start = offset + Math.round(1000 * item.getDouble("start"));
            if (cue == null || start - cue.start > 4000 || start - cue.end > 700 || cue.text.length() > 56) {
                if (cue != null) show.accept(cue);
                cue = new Cue();
                cue.start = start;
                cue.text = item.getString("word");
            } else {
                cue.text += " " + item.getString("word");
            }
            cue.end = offset + Math.round(1000 * item.getDouble("end")) + 150;
        }
        if (cue != null) show.accept(cue);
    }

    static void decode(Context context, Uri uri, Consumer<Cue> show) throws Exception {
        MediaExtractor input = new MediaExtractor();
        MediaCodec decoder = null;
        try {
            input.setDataSource(context, uri, null);
            for (int i = 0; i < input.getTrackCount(); i++) {
                MediaFormat format = input.getTrackFormat(i);
                String mime = format.getString(MediaFormat.KEY_MIME);
                if (!mime.startsWith("audio/")) continue;
                input.selectTrack(i);
                decoder = MediaCodec.createDecoderByType(mime);
                decoder.configure(format, null, null, 0);
                decoder.start();
                break;
            }
            if (decoder == null) throw new IOException("No audio track");
            try (Model model = new Model(modelPath(context));
                 Recognizer speech = new Recognizer(model, 16000f)) {
                speech.setWords(true);
                process(input, decoder, speech, show);
            }
        } finally {
            input.release();
            if (decoder != null) decoder.release();
        }
    }

    private static void process(MediaExtractor input, MediaCodec decoder, Recognizer speech,
                                Consumer<Cue> show) throws Exception {
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        boolean eof = false;
        long offset = -1;
        int phase = 0;
        while (!Thread.currentThread().isInterrupted()) {
            int slot = eof ? -1 : decoder.dequeueInputBuffer(10000);
            if (slot >= 0) {
                int n = input.readSampleData(decoder.getInputBuffer(slot), 0);
                eof = n < 0;
                decoder.queueInputBuffer(slot, 0, Math.max(0, n), eof ? 0 : input.getSampleTime(),
                        eof ? MediaCodec.BUFFER_FLAG_END_OF_STREAM : 0);
                if (!eof) input.advance();
            }
            int index = decoder.dequeueOutputBuffer(info, 10000);
            if (index < 0) continue;
            if (info.size > 0) {
                if (offset < 0) offset = Math.max(0, info.presentationTimeUs / 1000);
                MediaFormat format = decoder.getOutputFormat(index);
                int channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT);
                int rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE);
                if (format.containsKey(MediaFormat.KEY_PCM_ENCODING) &&
                    format.getInteger(MediaFormat.KEY_PCM_ENCODING) != AudioFormat.ENCODING_PCM_16BIT)
                    throw new IOException("Expected 16-bit PCM");
                ShortBuffer pcm = decoder.getOutputBuffer(index).order(ByteOrder.nativeOrder()).asShortBuffer();
                short[] mono = new short[2 + (int)(pcm.remaining() * 16000L / channels / rate)];
                int count = 0;
                while (pcm.remaining() >= channels) {
                    int sample = 0;
                    for (int c = 0; c < channels; c++) sample += pcm.get();
                    phase += 16000;
                    while (phase >= rate) {
                        phase -= rate;
                        mono[count++] = (short)(sample / channels);
                    }
                }
                if (count > 0 && speech.acceptWaveForm(mono, count)) emit(speech.getResult(), offset, show);
            }
            decoder.releaseOutputBuffer(index, false);
            if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                emit(speech.getFinalResult(), offset, show);
                return;
            }
        }
    }
}
