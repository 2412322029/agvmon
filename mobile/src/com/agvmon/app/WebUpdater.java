package com.agvmon.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Downloads and installs a new web bundle into the app's private storage. */
public final class WebUpdater {

    private static final String PREFS = "agvmon_shell";
    private static final String ACTIVE = "web_version";

    private static volatile String status = "idle";
    private static volatile boolean busy = false;

    private WebUpdater() {}

    public static String status() {
        return status;
    }

    public static String currentVersion(Context context) {
        String active = prefs(context).getString(ACTIVE, null);
        if (active != null && new File(webDir(context, active), "index.html").isFile()) return active;
        return bundledVersion(context);
    }

    public static String bundledVersion(Context context) {
        try (InputStream in = context.getAssets().open("app/version.json")) {
            return new JSONObject(readAll(in)).optString("version", "bundled");
        } catch (Exception e) {
            return "bundled";
        }
    }

    public static void apply(Context context, String version, String zipUrl, String sha256) {
        if (busy) {
            status = "error:busy";
            return;
        }
        if (version == null || !version.matches("[A-Za-z0-9._-]{1,64}")) {
            status = "error:bad version";
            return;
        }
        if (zipUrl == null || !(zipUrl.startsWith("http://") || zipUrl.startsWith("https://"))) {
            status = "error:bad url";
            return;
        }

        final Context appContext = context.getApplicationContext();
        busy = true;
        status = "downloading:0";
        new Thread(() -> {
            try {
                File temp = new File(appContext.getCacheDir(), "web-update.zip");
                download(zipUrl, temp);
                if (sha256 != null && !sha256.isEmpty()) {
                    if (!sha256(temp).equalsIgnoreCase(sha256)) throw new IOException("校验失败");
                }
                File target = webDir(appContext, version);
                deleteRecursively(target);
                unzip(temp, target);
                if (!new File(target, "index.html").isFile()) throw new IOException("压缩包缺少 index.html");
                prefs(appContext).edit().putString(ACTIVE, version).apply();
                cleanup(appContext, version);
                //noinspection ResultOfMethodCallIgnored
                temp.delete();
                status = "done:" + version;
            } catch (Exception e) {
                String message = e.getMessage();
                status = "error:" + (message == null || message.isEmpty() ? e.getClass().getSimpleName() : message);
            } finally {
                busy = false;
            }
        }, "web-update").start();
    }

    private static void download(String url, File dest) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        try {
            connection.setInstanceFollowRedirects(true);
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(30000);
            int code = connection.getResponseCode();
            if (code >= 400) throw new IOException("HTTP " + code);
            long total = connection.getContentLengthLong();
            try (InputStream in = connection.getInputStream(); OutputStream out = new FileOutputStream(dest)) {
                byte[] buffer = new byte[64 * 1024];
                long done = 0;
                String last = "";
                int n;
                while ((n = in.read(buffer)) != -1) {
                    out.write(buffer, 0, n);
                    done += n;
                    String current = total > 0 ? String.valueOf(done * 100 / total) : (done / 1024) + "KB";
                    if (!current.equals(last)) {
                        status = "downloading:" + current;
                        last = current;
                    }
                }
            }
        } finally {
            connection.disconnect();
        }
    }

    private static String sha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(file)) {
            byte[] buffer = new byte[64 * 1024];
            int n;
            while ((n = in.read(buffer)) != -1) digest.update(buffer, 0, n);
        }
        StringBuilder hex = new StringBuilder();
        for (byte b : digest.digest()) hex.append(String.format("%02x", b));
        return hex.toString();
    }

    private static void unzip(File zip, File target) throws IOException {
        if (!target.mkdirs() && !target.isDirectory()) throw new IOException("无法创建目录");
        String root = target.getCanonicalPath();
        try (ZipInputStream in = new ZipInputStream(new FileInputStream(zip))) {
            ZipEntry entry;
            byte[] buffer = new byte[64 * 1024];
            while ((entry = in.getNextEntry()) != null) {
                File out = new File(target, entry.getName());
                String outPath = out.getCanonicalPath();
                if (!outPath.equals(root) && !outPath.startsWith(root + File.separator)) {
                    throw new IOException("压缩包路径非法");
                }
                if (entry.isDirectory()) {
                    out.mkdirs();
                    continue;
                }
                File parent = out.getParentFile();
                if (parent != null && !parent.mkdirs() && !parent.isDirectory()) throw new IOException("无法创建目录");
                try (OutputStream os = new FileOutputStream(out)) {
                    int n;
                    while ((n = in.read(buffer)) != -1) os.write(buffer, 0, n);
                }
            }
        }
    }

    private static void cleanup(Context context, String keep) {
        File[] children = new File(context.getFilesDir(), "web").listFiles();
        if (children == null) return;
        for (File child : children) {
            if (!child.getName().equals(keep)) deleteRecursively(child);
        }
    }

    private static File webDir(Context context, String version) {
        return new File(context.getFilesDir(), "web/" + version);
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[4096];
        int n;
        while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
        return out.toString("UTF-8");
    }

    private static void deleteRecursively(File file) {
        if (file == null || !file.exists()) return;
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children != null) for (File child : children) deleteRecursively(child);
        }
        //noinspection ResultOfMethodCallIgnored
        file.delete();
    }
}