package app.unlock;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** Màn hình kích hoạt / gia hạn dùng chung (giống app Gọi Mã Hóa, Đo Sóng CGI). */
public class UnlockActivity extends Activity {

    private float dp;

    private int px(float v) { return Math.round(v * dp); }

    private GradientDrawable round(int color, int stroke) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(px(10));
        if (stroke != 0) g.setStroke(px(1), stroke);
        return g;
    }

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        dp = getResources().getDisplayMetrics().density;
        if (Activation.isActivated(this)) { openApp(); return; }
        try { getWindow().setStatusBarColor(0xFF0F3D5E); } catch (Throwable ignored) { }

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setPadding(px(24), px(48), px(24), px(24));

        boolean expired = Activation.wasExpired(this);
        TextView t = new TextView(this);
        t.setText(expired ? "⏰ Hết hạn sử dụng" : "🔒 Kích hoạt ứng dụng");
        t.setTextColor(Color.WHITE);
        t.setTextSize(22);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setGravity(Gravity.CENTER);
        root.addView(t);

        TextView n = new TextView(this);
        n.setText(expired
                ? "Thời hạn dùng app đã hết. Gửi MÃ MÁY MỚI bên dưới cho người quản lý để nhận mã gia hạn. Dữ liệu trong app vẫn được giữ nguyên."
                : "Ứng dụng cần được kích hoạt trước khi dùng. Gửi mã máy bên dưới cho người quản lý để nhận mã mở khóa.");
        n.setTextColor(0xFFCBD5E1);
        n.setTextSize(14);
        n.setGravity(Gravity.CENTER);
        n.setPadding(0, px(12), 0, px(16));
        root.addView(n);

        TextView lb = new TextView(this);
        lb.setText("Mã máy của bạn");
        lb.setTextColor(0xFF94A3B8);
        lb.setTextSize(13);
        root.addView(lb);

        final String code = Activation.deviceCodeShow(this);
        TextView tvCode = new TextView(this);
        tvCode.setText(code);
        tvCode.setTextColor(Color.WHITE);
        tvCode.setTextSize(20);
        tvCode.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        tvCode.setGravity(Gravity.CENTER);
        tvCode.setPadding(px(8), px(12), px(8), px(12));
        tvCode.setBackground(round(0xFF16324A, 0xFF22C55E));
        tvCode.setTextIsSelectable(true);
        root.addView(tvCode, new LinearLayout.LayoutParams(-1, -2));

        Button cp = new Button(this);
        cp.setText("📋 Sao chép mã máy");
        cp.setAllCaps(false);
        cp.setTextColor(0xFF243141);
        cp.setBackground(round(0xFFE6E9EC, 0xFFCDD4DA));
        cp.setOnClickListener(new android.view.View.OnClickListener() { @Override public void onClick(android.view.View v) {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("Ma may", code.replace("-", "")));
            Toast.makeText(UnlockActivity.this, "Đã sao chép mã máy", Toast.LENGTH_SHORT).show();
        } });
        LinearLayout.LayoutParams lpCp = new LinearLayout.LayoutParams(-1, px(44));
        lpCp.topMargin = px(8);
        root.addView(cp, lpCp);

        final EditText in = new EditText(this);
        in.setHint("Dán mã chạy app (hex)");
        in.setTextSize(14);
        in.setTypeface(Typeface.MONOSPACE);
        in.setTextColor(0xFF111827);
        in.setHintTextColor(0xFF9CA3AF);
        in.setBackground(round(Color.WHITE, 0xFFCDD4DA));
        in.setPadding(px(10), px(10), px(10), px(10));
        in.setMinLines(3);
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        LinearLayout.LayoutParams lpIn = new LinearLayout.LayoutParams(-1, -2);
        lpIn.topMargin = px(24);
        root.addView(in, lpIn);

        Button ok = new Button(this);
        ok.setText("Mở khóa");
        ok.setAllCaps(false);
        ok.setTextColor(Color.WHITE);
        ok.setTypeface(Typeface.DEFAULT_BOLD);
        ok.setBackground(round(0xFF22C55E, 0));
        ok.setOnClickListener(new android.view.View.OnClickListener() { @Override public void onClick(android.view.View v) {
            String val = in.getText().toString();
            if (val.trim().isEmpty()) { Toast.makeText(UnlockActivity.this, "Nhập mã mở khóa", Toast.LENGTH_SHORT).show(); return; }
            if (Activation.tryActivate(UnlockActivity.this, val)) {
                long mins = Activation.currentMinutes(UnlockActivity.this);
                Toast.makeText(UnlockActivity.this, mins == 0 ? "Mở khóa thành công • Vĩnh viễn"
                        : "Mở khóa thành công • Thời hạn " + Activation.durationText(mins * 60000L) + ", tính từ bây giờ", Toast.LENGTH_LONG).show();
                openApp();
            } else {
                Toast.makeText(UnlockActivity.this, "Mã mở khóa không đúng hoặc không phải của máy này", Toast.LENGTH_LONG).show();
            }
        } });
        LinearLayout.LayoutParams lpOk = new LinearLayout.LayoutParams(-1, px(48));
        lpOk.topMargin = px(12);
        root.addView(ok, lpOk);

        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setBackgroundColor(0xFF0F3D5E);
        sv.addView(root);
        setContentView(sv);
    }

    /** Mở lại màn hình chính của app. */
    private void openApp() {
        Intent i = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (i != null) {
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
            startActivity(i);
        }
        finish();
    }

    @Override
    public void onBackPressed() {
        // chưa kích hoạt: thoát hẳn, không vào app
        finishAffinity();
    }
}
