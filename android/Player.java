package dev.astra.offlineplayer;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.concurrent.*;

public final class Player extends Activity {
    private final Handler handler = new Handler(android.os.Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final TreeMap<Long, Speech.Cue> cues = new TreeMap<>();
    private VideoView video;
    private TextView subtitle, status;
    private Button cc;
    private Uri source;
    private Future<?> job;
    private int generation;
    private boolean enabled, resume;
    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private final Runnable update = new Runnable() {
        public void run() {
            long ms = video.getCurrentPosition();
            Map.Entry<Long, Speech.Cue> hit = cues.floorEntry(ms);
            String text = enabled && hit != null && ms < hit.getValue().end ? hit.getValue().text : "";
            if (!text.contentEquals(subtitle.getText())) subtitle.setText(text);
            subtitle.setVisibility(text.isEmpty() ? View.GONE : View.VISIBLE);
            handler.postDelayed(this, 100);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0xff101827);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(14),dp(6),dp(10),dp(6));
        TextView title = new TextView(this);
        title.setText("Astra");
        title.setTextSize(24);
        title.setTextColor(0xff77e2ce);
        bar.addView(title, new LinearLayout.LayoutParams(0,-2,1));
        Button open = new Button(this);
        open.setText("Open video");
        open.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("video/*"), 1));
        bar.addView(open);
        cc = new Button(this);
        cc.setEnabled(false);
        cc.setText("CC off");
        cc.setOnClickListener(v -> {
            enabled = !enabled;
            cc.setText(enabled ? "CC on" : "CC off");
            if (enabled && job == null) transcribe();
        });
        bar.addView(cc);
        root.addView(bar);
        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(Color.BLACK);
        video = new VideoView(this);
        video.setMediaController(new MediaController(this));
        video.setOnPreparedListener(mp -> cc.setEnabled(true));
        frame.addView(video, new FrameLayout.LayoutParams(-1,-1,Gravity.CENTER));
        subtitle = new TextView(this);
        subtitle.setGravity(Gravity.CENTER);
        subtitle.setTextColor(Color.WHITE);
        subtitle.setBackgroundColor(0xd0000000);
        subtitle.setTextSize(20);
        subtitle.setPadding(dp(10),dp(4),dp(10),dp(4));
        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL);
        params.setMargins(dp(16),0,dp(16),dp(28));
        frame.addView(subtitle,params);
        root.addView(frame,new LinearLayout.LayoutParams(-1,0,1));
        status = new TextView(this);
        status.setPadding(dp(16),dp(12),dp(16),dp(12));
        status.setText("Open a local video to start · English captions work offline");
        root.addView(status);
        setContentView(root);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request,result,data);
        if (request != 1 || result != RESULT_OK || data == null || data.getData() == null) return;
        generation++;
        if (job != null) job.cancel(true);
        job = null;
        cues.clear();
        enabled = resume = false;
        cc.setEnabled(false);
        cc.setText("CC off");
        status.setText("Tap video for controls · CC generates English subtitles");
        source = data.getData();
        video.setVideoURI(source);
        video.start();
    }

    private void transcribe() {
        final int token = generation;
        final Uri media = source;
        status.setText("Preparing offline captions…");
        job = worker.submit(() -> {
            try {
                Speech.decode(getApplicationContext(), media, cue -> runOnUiThread(() -> {
                    if (token != generation) return;
                    cues.put(cue.start, cue);
                    status.setText("Captioned through " + cue.end / 1000 + " s · Processing…");
                }));
                runOnUiThread(() -> {
                    if (token == generation) status.setText(cues.isEmpty() ? "No speech detected" : "English captions ready");
                });
            } catch (Exception | LinkageError e) {
                runOnUiThread(() -> {
                    if (token != generation) return;
                    job = null;
                    enabled = false;
                    cc.setText("CC off");
                    status.setText("Caption error · " + e.getMessage());
                });
            }
        });
    }

    @Override protected void onPause() {
        handler.removeCallbacks(update);
        resume = video.isPlaying();
        video.pause();
        super.onPause();
    }
    @Override protected void onResume() {
        super.onResume();
        if (resume) video.start();
        handler.post(update);
    }
    @Override protected void onDestroy() {
        generation++;
        worker.shutdownNow();
        video.stopPlayback();
        super.onDestroy();
    }
}
