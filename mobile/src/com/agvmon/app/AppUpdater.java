package com.agvmon.app;

import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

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

/** Downloads a signed APK and hands it to the system package installer. */
public final class AppUpdater {

    public static final String UPDATE_BASE = "https://unrun.top";

    private static volatile String status = "idle";
    private static volatile boolean busy = false;
    private static volatile String checkStatus = "idle";
    private static volatile String manifest = "";

    private AppUpdater() {}

    public static String status() {
        return status;
    }

    public static String checkStatus() {
        return checkStatus;
    }

    public static String manifest() {
        return manifest;
    }

    /** Fetch the Android manifest from the cloud update server in the background. */
    public static void check() {
        checkStatus = "checking";
        new Thread(() -> {
            HttpURLConnection connection = null;
            try {
                URL url = new URL(UPDATE_BASE + "/agvmon/api/update/latest-android.json");
                connection = (HttpURLConnection) url.openConnection();
                connection.setConnectTimeout(5000);
                connection.setReadTimeout(5000);
                int code = connection.getResponseCode();
                if (code == 404) {
                    manifest = "";
                    checkStatus = "none";
                    return;
                }
                if (code >= 400) throw new IOException("HTTP " + code);
                try (InputStream in = connection.getInputStream()) {
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    byte[] buffer = new byte[4096];
                    int n;
                    while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
                    manifest = out.toString("UTF-8");
                }
                checkStatus = "done";
            } catch (Exception e) {
                String message = e.getMessage();
                checkStatus = "error:" + (message == null || message.isEmpty() ? e.getClass().getSimpleName() : message);
            } finally {
                if (connection != null) connection.disconnect();
            }
        }, "apk-check").start();
    }

    public static int currentVersionCode(Context context) {
        try {
            PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            if (Build.VERSION.SDK_INT >= 28) return (int) info.getLongVersionCode();
            return info.versionCode;
        } catch (PackageManager.NameNotFoundException e) {
            return 0;
        }
    }

    public static String currentVersionName(Context context) {
        try {
            PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            return info.versionName == null ? "" : info.versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return "";
        }
    }

    public static void apply(Context context, int versionCode, String apkUrl, String sha256) {
        if (busy) {
            status = "error:busy";
            return;
        }
        if (apkUrl == null || !(apkUrl.startsWith("http://") || apkUrl.startsWith("https://"))) {
            status = "error:bad url";
            return;
        }
        if (!context.getPackageManager().canRequestPackageInstalls()) {
            openInstallSettings(context);
            status = "need_permission";
            return;
        }

        final Context appContext = context.getApplicationContext();
        busy = true;
        status = "downloading:0";
        new Thread(() -> {
            try {
                File dir = new File(appContext.getFilesDir(), "update");
                if (!dir.mkdirs() && !dir.isDirectory()) throw new IOException("无法创建目录");
                File apk = new File(dir, "agvmon.apk");
                if (!(apk.isFile() && sha256 != null && !sha256.isEmpty() && sha256(apk).equalsIgnoreCase(sha256))) {
                    download(apkUrl, apk);
                    if (sha256 != null && !sha256.isEmpty() && !sha256(apk).equalsIgnoreCase(sha256)) {
                        //noinspection ResultOfMethodCallIgnored
                        apk.delete();
                        throw new IOException("校验失败");
                    }
                }
                PackageInfo archive = appContext.getPackageManager().getPackageArchiveInfo(apk.getAbsolutePath(), 0);
                if (archive == null || !appContext.getPackageName().equals(archive.packageName)) {
                    throw new IOException("安装包不匹配");
                }
                int archiveCode = Build.VERSION.SDK_INT >= 28 ? (int) archive.getLongVersionCode() : archive.versionCode;
                if (archiveCode < versionCode) throw new IOException("版本号不匹配");
                status = "ready";
                launchInstaller(appContext);
            } catch (Exception e) {
                String message = e.getMessage();
                status = "error:" + (message == null || message.isEmpty() ? e.getClass().getSimpleName() : message);
            } finally {
                busy = false;
            }
        }, "apk-update").start();
    }

    private static void launchInstaller(Context context) {
        Uri uri = ApkProvider.uri();
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setDataAndType(uri, "application/vnd.android.package-archive");
        intent.setClipData(ClipData.newRawUri("", uri));
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            context.startActivity(intent);
        } catch (ActivityNotFoundException e) {
            status = "error:no installer";
        }
    }

    private static void openInstallSettings(Context context) {
        try {
            Intent intent = new Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:" + context.getPackageName())
            );
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
        } catch (ActivityNotFoundException e) {
            try {
                Intent fallback = new Intent(Settings.ACTION_SECURITY_SETTINGS);
                fallback.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                context.startActivity(fallback);
            } catch (ActivityNotFoundException ignored) {
            }
        }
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
}