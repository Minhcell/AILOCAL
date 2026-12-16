package app.unlock;

import android.app.Activity;
import android.app.Application;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;

/**
 * Tự chạy khi app khởi động (khai báo provider trong AndroidManifest), không cần sửa code app.
 * Mọi màn hình của app: chưa kích hoạt / hết hạn → chuyển sang màn hình kích hoạt.
 * Khi app đang mở: kiểm tra hạn mỗi 30 giây (mỗi 5 giây khi còn dưới 2 phút).
 */
public class UnlockInit extends ContentProvider {

    private final Handler h = new Handler(Looper.getMainLooper());
    private Activity current;

    private final Runnable check = new Runnable() {
        @Override public void run() {
            Activity a = current;
            if (a == null) return;
            if (!guard(a)) return;
            long r = Activation.remainingMs(a);
            h.postDelayed(this, r >= 0 && r < 120000 ? 5000 : 30000);
        }
    };

    /** true = được dùng tiếp; false = đã chuyển sang màn hình kích hoạt. */
    private static boolean guard(Activity a) {
        if (a instanceof UnlockActivity) return true;
        if (Activation.isActivated(a)) return true;
        Intent i = new Intent(a, UnlockActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        a.startActivity(i);
        a.finish();
        return false;
    }

    @Override
    public boolean onCreate() {
        if (!Activation.gateOn()) return true; // chưa gắn khóa công khai: app chạy bình thường
        Application app = (Application) getContext().getApplicationContext();
        app.registerActivityLifecycleCallbacks(new Application.ActivityLifecycleCallbacks() {
            @Override public void onActivityCreated(Activity a, Bundle b) { guard(a); }
            @Override public void onActivityStarted(Activity a) { }
            @Override public void onActivityResumed(Activity a) {
                current = a;
                h.removeCallbacks(check);
                if (guard(a)) h.postDelayed(check, 5000);
            }
            @Override public void onActivityPaused(Activity a) {
                if (current == a) { current = null; h.removeCallbacks(check); }
            }
            @Override public void onActivityStopped(Activity a) { }
            @Override public void onActivitySaveInstanceState(Activity a, Bundle b) { }
            @Override public void onActivityDestroyed(Activity a) { }
        });
        return true;
    }

    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) { return null; }
    @Override public String getType(Uri u) { return null; }
    @Override public Uri insert(Uri u, ContentValues v) { return null; }
    @Override public int delete(Uri u, String s, String[] a) { return 0; }
    @Override public int update(Uri u, ContentValues v, String s, String[] a) { return 0; }
}
