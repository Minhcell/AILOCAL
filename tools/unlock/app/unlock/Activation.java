package app.unlock;

import android.content.Context;
import android.content.SharedPreferences;

import java.io.ByteArrayOutputStream;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.AlgorithmParameters;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.SecureRandom;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPublicKeySpec;
import java.util.Arrays;

/**
 * Kích hoạt bằng chữ ký số (giống app Gọi Ẩn): app chỉ chứa KHÓA CÔNG KHAI nên chỉ kiểm tra được,
 * không tạo được mã. Người quản lý dùng TaoMaKhoa.html (câu mật khẩu riêng) để ký "unlock2|MÃMÁY".
 * GitHub chèn khóa công khai khi build (secret UNLOCK_PUBKEY); để trống = không yêu cầu kích hoạt.
 */
public final class Activation {
    static final String PUBKEY = "__UNLOCKPUB__";
    private static final String P = "act_unlock";

    private Activation() { }

    public static boolean gateOn() {
        return PUBKEY.length() > 20 && !PUBKEY.startsWith("__");
    }

    private static SharedPreferences sp(Context c) { return c.getSharedPreferences(P, Context.MODE_PRIVATE); }

    /**
     * Mã máy 28 ký tự hex, cùng kiểu app Gọi Mã Hóa v4.15:
     * 12 hex ngẫu nhiên theo lần cài + 16 hex mã thiết bị (ANDROID_ID) ở cuối
     * (công cụ Tạo Mã Khóa giải 16 hex cuối ra số thập phân để ghi sổ).
     */
    public static String deviceCodeRaw(Context c) {
        SharedPreferences s = sp(c);
        String id = s.getString("installId", null);
        if (id == null || id.length() < 16) {
            byte[] r = new byte[12];
            new SecureRandom().nextBytes(r);
            StringBuilder b = new StringBuilder();
            String a = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
            for (byte x : r) b.append(a.charAt((x & 0xFF) % 32)).append(a.charAt(((x & 0xFF) >> 3) % 32));
            id = b.toString();
            s.edit().putString("installId", id).commit();
        }
        String head;
        try {
            int gen = s.getInt("gen", 0); // tăng mỗi lần hết hạn → ra mã máy mới để xin gia hạn
            String seed = gen > 0 ? "dev2|" + id + "|" + gen : "dev2|" + id;
            byte[] h = MessageDigest.getInstance("SHA-256").digest(seed.getBytes(StandardCharsets.UTF_8));
            StringBuilder o = new StringBuilder();
            for (int i = 0; i < 6; i++) o.append(String.format("%02X", h[i] & 0xFF));
            head = o.toString();
        } catch (Exception e) {
            head = "000000000000";
        }
        return head + deviceId16(c);
    }

    private static String deviceId16(Context c) {
        String a = "";
        try {
            a = android.provider.Settings.Secure.getString(c.getContentResolver(), android.provider.Settings.Secure.ANDROID_ID);
            if (a == null) a = "";
            a = a.replaceAll("[^0-9a-fA-F]", "");
            if (a.length() > 16) a = a.substring(0, 16);
            if (!a.isEmpty()) while (a.length() < 16) a = "0" + a;
        } catch (Exception ignored) { a = ""; }
        if (a.length() < 16) { // không lấy được: dùng mã ổn định lưu riêng
            SharedPreferences s = sp(c);
            a = s.getString("devId16", "");
            if (a.length() < 16) {
                byte[] r = new byte[8];
                new SecureRandom().nextBytes(r);
                StringBuilder b = new StringBuilder();
                for (byte x : r) b.append(String.format("%02X", x & 0xFF));
                a = b.toString();
                s.edit().putString("devId16", a).commit();
            }
        }
        return a.toUpperCase();
    }

    public static String deviceCodeShow(Context c) {
        String r = deviceCodeRaw(c);
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < r.length(); i += 4) {
            if (b.length() > 0) b.append('-');
            b.append(r, i, Math.min(r.length(), i + 4));
        }
        return b.toString();
    }

    // ---------------- kích hoạt có thời hạn ----------------
    // Mã vĩnh viễn: 64 byte chữ ký "unlock2|MÃMÁY" (kiểu cũ, dùng chung Gọi Mã Hóa).
    // Mã có hạn : 64 byte chữ ký "unlock3|MÃMÁY|SỐPHÚT" + 4 byte số phút. Bắt đầu tính khi nhập mã.

    private static String cacheKey;
    private static long cacheMins = -1;

    /** Số phút của mã (0 = vĩnh viễn), -1 = mã sai. */
    static long codeMinutes(String dev, String hex) {
        String key = dev + "|" + hex;
        if (key.equals(cacheKey)) return cacheMins;
        long m = -1;
        if (hex.length() == 128) {
            if (verify(dev, hex)) m = 0;
        } else if (hex.length() == 136) {
            try {
                long mins = Long.parseLong(hex.substring(128), 16);
                if (mins > 0 && verifyMsg("unlock3|" + dev + "|" + mins, hex.substring(0, 128))) m = mins;
            } catch (Exception ignored) { }
        }
        cacheKey = key;
        cacheMins = m;
        return m;
    }

    /** Giờ hiện tại không lùi được: lấy lớn nhất giữa đồng hồ máy và mốc đã thấy (chống chỉnh lùi giờ). */
    private static long now(Context c) {
        SharedPreferences s = sp(c);
        long seen = s.getLong("maxSeen", 0);
        long n = Math.max(System.currentTimeMillis(), seen);
        if (n - seen > 30000) s.edit().putLong("maxSeen", n).apply();
        return n;
    }

    /** Đã kích hoạt và còn hạn. Hết hạn thì tự khóa, đổi sang mã máy mới để gia hạn. */
    public static boolean isActivated(Context c) {
        if (!gateOn()) return true;
        SharedPreferences s = sp(c);
        String sig = s.getString("sig", null);
        if (sig == null) return false;
        long mins = codeMinutes(deviceCodeRaw(c), sig);
        if (mins < 0) return false;
        if (mins == 0) return true;
        long end = s.getLong("start", 0) + mins * 60000L;
        if (now(c) < end) return true;
        // hết hạn
        s.edit().remove("sig").remove("start").putInt("gen", s.getInt("gen", 0) + 1).putBoolean("expired", true).commit();
        cacheKey = null;
        return false;
    }

    /** Thời gian còn lại (ms); -1 = vĩnh viễn hoặc không bật khóa. */
    public static long remainingMs(Context c) {
        if (!gateOn()) return -1;
        SharedPreferences s = sp(c);
        String sig = s.getString("sig", null);
        if (sig == null) return 0;
        long mins = codeMinutes(deviceCodeRaw(c), sig);
        if (mins <= 0) return mins == 0 ? -1 : 0;
        return Math.max(0, s.getLong("start", 0) + mins * 60000L - now(c));
    }

    /** Thời điểm hết hạn (ms), 0 nếu vĩnh viễn. */
    public static long expiresAt(Context c) {
        long r = remainingMs(c);
        return r < 0 ? 0 : now(c) + r;
    }

    /** App vừa bị khóa vì hết hạn (để màn khóa ghi "gia hạn"). */
    public static boolean wasExpired(Context c) { return sp(c).getBoolean("expired", false); }

    public static String durationText(long ms) {
        if (ms < 0) return "Vĩnh viễn";
        long m = ms / 60000;
        long d = m / 1440, h = (m % 1440) / 60, mm = m % 60;
        StringBuilder b = new StringBuilder();
        if (d > 0) b.append(d).append(" ngày ");
        if (h > 0) b.append(h).append(" giờ ");
        if (d == 0) b.append(mm).append(" phút");
        return b.toString().trim();
    }

    public static boolean tryActivate(Context c, String input) {
        if (input == null) return false;
        String hex = input.toUpperCase().replaceAll("[^0-9A-F]", "");
        long mins = codeMinutes(deviceCodeRaw(c), hex);
        if (mins < 0) return false;
        sp(c).edit().putString("sig", hex).putLong("start", now(c)).putBoolean("expired", false).commit();
        return true;
    }

    /** Thời hạn (phút) của mã đang dùng: 0 = vĩnh viễn. */
    public static long currentMinutes(Context c) {
        String sig = sp(c).getString("sig", null);
        return sig == null ? -1 : codeMinutes(deviceCodeRaw(c), sig);
    }

    static boolean verify(String dev, String sigHex) {
        return verifyMsg("unlock2|" + dev, sigHex);
    }

    static boolean verifyMsg(String msg, String sigHex) {
        try {
            if (sigHex.length() % 2 == 1) sigHex = sigHex.substring(0, sigHex.length() - 1);
            byte[] sig = new byte[sigHex.length() / 2];
            for (int i = 0; i < sig.length; i++) sig[i] = (byte) Integer.parseInt(sigHex.substring(i * 2, i * 2 + 2), 16);
            if (sig.length != 64) return false;
            Signature v = Signature.getInstance("SHA256withECDSA");
            v.initVerify(publicKey());
            v.update(msg.getBytes(StandardCharsets.UTF_8));
            return v.verify(toDer(sig));
        } catch (Exception e) {
            return false;
        }
    }

    private static PublicKey publicKey() throws Exception {
        String s = PUBKEY.trim().replace('+', '-').replace('/', '_').replace("=", "");
        byte[] raw = android.util.Base64.decode(s, android.util.Base64.URL_SAFE | android.util.Base64.NO_WRAP | android.util.Base64.NO_PADDING);
        return keyFromRaw(raw);
    }

    static PublicKey keyFromRaw(byte[] raw) throws Exception {
        if (raw.length != 65 || raw[0] != 4) throw new IllegalArgumentException("bad key");
        BigInteger x = new BigInteger(1, Arrays.copyOfRange(raw, 1, 33));
        BigInteger y = new BigInteger(1, Arrays.copyOfRange(raw, 33, 65));
        AlgorithmParameters ap = AlgorithmParameters.getInstance("EC");
        ap.init(new ECGenParameterSpec("secp256r1"));
        ECParameterSpec ps = ap.getParameterSpec(ECParameterSpec.class);
        return KeyFactory.getInstance("EC").generatePublic(new ECPublicKeySpec(new ECPoint(x, y), ps));
    }

    /** Chữ ký dạng r||s (64 byte) → DER cho Java. */
    static byte[] toDer(byte[] rs) {
        byte[] r = intDer(Arrays.copyOfRange(rs, 0, 32));
        byte[] s = intDer(Arrays.copyOfRange(rs, 32, 64));
        ByteArrayOutputStream o = new ByteArrayOutputStream();
        o.write(0x30);
        o.write(r.length + s.length);
        o.write(r, 0, r.length);
        o.write(s, 0, s.length);
        return o.toByteArray();
    }

    private static byte[] intDer(byte[] v) {
        int i = 0;
        while (i < v.length - 1 && v[i] == 0) i++;
        byte[] t = Arrays.copyOfRange(v, i, v.length);
        boolean pad = (t[0] & 0x80) != 0;
        byte[] out = new byte[t.length + (pad ? 1 : 0) + 2];
        out[0] = 0x02;
        out[1] = (byte) (t.length + (pad ? 1 : 0));
        System.arraycopy(t, 0, out, pad ? 3 : 2, t.length);
        return out;
    }
}
