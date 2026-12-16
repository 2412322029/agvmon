package com.agvmon.app;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Message;
import android.os.SystemClock;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.MediaStore;
import android.provider.Settings;
import android.util.Base64;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.json.JSONObject;

/**
 * Minimal shell: serves the bundled web app from a loopback HTTP server and
 * proxies its API/WebSocket traffic to the server picked in the app's
 * /servers page.
 *
 * 127.0.0.2 is used instead of 127.0.0.1 so the frontend's "am I on the server
 * machine" checks keep treating the phone as a remote client.
 */
public class MainActivity extends Activity {

    private static final String PREFS_NAME = "agvmon_shell";
    private static final String STATE_KEY = "state";
    private static final String ROUTE_KEY = "last_route";
    private static final String BIND_ADDRESS = "127.0.0.2";
    private static final int BASE_PORT = 18765;
    private static final String SERVER_PATH = "/servers";
    private static final int CAMERA_REQUEST = 1001;
    private static final int NOTIFICATION_REQUEST = 1002;
    private static final int FILE_CHOOSER_REQUEST = 1003;
    private static final int STORAGE_REQUEST = 1004;
    private static final String ALERT_CHANNEL = "agvmon_alert";
    private static final long LOADING_TIMEOUT_MS = 4000;

    private WebView webView;
    private View loadingView;
    private LocalServer server;
    private String origin;
    private PermissionRequest pendingCameraRequest;
    private ValueCallback<Uri[]> fileChooserCallback;
    private Uri cameraCaptureUri;
    private final Runnable loadingTimeout = this::hideLoading;
    private long lastBackAt = 0;
    private long lastUpdateCheckAt = 0;
    private boolean updateDialogShowing = false;
    private boolean clearHistoryOnFinish = false;

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        int background = shellBackground();
        getWindow().setBackgroundDrawable(new ColorDrawable(background));
        applySystemBarColors(background);

        FrameLayout root = new FrameLayout(this);
        webView = new WebView(this);
        webView.setBackgroundColor(background);
        root.addView(webView, new FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        loadingView = new View(this);
        loadingView.setBackgroundColor(background);
        loadingView.setClickable(true);
        root.addView(loadingView, new FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setSupportMultipleWindows(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);
        // 自定义 UA，让服务端看到的客户端身份是「应用名/版本 + Chrome 版本」
        settings.setUserAgentString(buildUserAgent(settings.getUserAgentString()));

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                super.onPageStarted(view, url, favicon);
                rememberRoute(url);
                if (isLocalPage(url)) showLoading();
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                rememberRoute(url);
                if (isLocalPage(url)) hideLoading();
                if (clearHistoryOnFinish) {
                    // 进入 App 的首个页面即历史栈底：退到这里再按返回就退出
                    view.clearHistory();
                    clearHistoryOnFinish = false;
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                if (request.isForMainFrame()) hideLoading();
            }

            @Override
            public void doUpdateVisitedHistory(WebView view, String url, boolean isReload) {
                super.doUpdateVisitedHistory(view, url, isReload);
                rememberRoute(url);
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(PermissionRequest request) {
                handleCameraRequest(request);
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (fileChooserCallback != null) {
                    fileChooserCallback.onReceiveValue(null);
                    fileChooserCallback = null;
                }
                fileChooserCallback = callback;
                cameraCaptureUri = null;
                try {
                    if (params != null && params.isCaptureEnabled() && wantsImage(params.getAcceptTypes())) {
                        File file = new File(getCacheDir(), "capture-" + System.currentTimeMillis() + ".jpg");
                        cameraCaptureUri = TempFileProvider.uriFor(file);
                        Intent intent = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
                        intent.putExtra(MediaStore.EXTRA_OUTPUT, cameraCaptureUri);
                        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                        startActivityForResult(intent, FILE_CHOOSER_REQUEST);
                    } else {
                        Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                        intent.addCategory(Intent.CATEGORY_OPENABLE);
                        List<String> mimes = collectMimeTypes(params);
                        String type = pickMimeType(mimes);
                        intent.setType(type);
                        if ("*/*".equals(type) && !mimes.isEmpty()) {
                            intent.putExtra(Intent.EXTRA_MIME_TYPES, mimes.toArray(new String[0]));
                        }
                        if (params != null && params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
                            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                        }
                        startActivityForResult(Intent.createChooser(intent, "选择文件"), FILE_CHOOSER_REQUEST);
                    }
                    return true;
                } catch (Exception e) {
                    fileChooserCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
            }

            @Override
            public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture,
                                          Message resultMsg) {
                WebView popup = new WebView(MainActivity.this);
                popup.getSettings().setJavaScriptEnabled(true);
                popup.setWebViewClient(new WebViewClient() {
                    @Override
                    public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest request) {
                        String url = request.getUrl() == null ? null : request.getUrl().toString();
                        v.post(v::destroy);
                        openLink(url);
                        return true;
                    }
                });
                WebView.WebViewTransport transport = (WebView.WebViewTransport) resultMsg.obj;
                transport.setWebView(popup);
                resultMsg.sendToTarget();
                return true;
            }
        });
        webView.setDownloadListener(this::handleDownload);
        webView.addJavascriptInterface(new ShellBridge(), "AndroidShell");

        if (Build.VERSION.SDK_INT >= 33
            && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATION_REQUEST);
        }

        loadingView.postDelayed(loadingTimeout, LOADING_TIMEOUT_MS);

        try {
            server = startServer();
            origin = server.getOrigin();
            String target = lastOkServer();
            clearHistoryOnFinish = true;
            if (target != null) {
                // 上次成功进入过的服务器：直接进 App
                server.setTarget(target);
                webView.loadUrl(origin + lastRoute());
            } else {
                // 未连接：进入前端的服务器选择页
                webView.loadUrl(origin + SERVER_PATH);
            }
        } catch (IOException e) {
            origin = null;
            hideLoading();
            toastOnUi("本地服务启动失败：" + (e.getMessage() == null ? "" : e.getMessage()));
        }
        maybeCheckUpdates();
    }

    private LocalServer startServer() throws IOException {
        LocalServer.Content app = new LocalServer.Content() {
            @Override
            public boolean exists(String path) {
                try {
                    open(path);
                    return true;
                } catch (IOException e) {
                    return false;
                }
            }

            @Override
            public InputStream open(String path) throws IOException {
                String version = prefs().getString("web_version", null);
                if (version != null && version.matches("[A-Za-z0-9._-]{1,64}")) {
                    File root = new File(getFilesDir(), "web/" + version);
                    File file = new File(root, path);
                    String rootPath = root.getCanonicalPath();
                    String filePath = file.getCanonicalPath();
                    if (file.isFile() && filePath.startsWith(rootPath + File.separator)) {
                        return new FileInputStream(file);
                    }
                }
                return getAssets().open("app/" + path);
            }
        };

        IOException last = null;
        for (String address : new String[]{BIND_ADDRESS, "127.0.0.1"}) {
            for (int port = BASE_PORT; port < BASE_PORT + 10; port++) {
                try {
                    LocalServer candidate = new LocalServer(address, port, app);
                    candidate.start();
                    return candidate;
                } catch (IOException e) {
                    last = e;
                }
            }
        }
        throw last != null ? last : new IOException("no port");
    }

    private void showLoading() {
        loadingView.removeCallbacks(loadingTimeout);
        loadingView.animate().cancel();
        loadingView.setAlpha(1f);
        loadingView.setVisibility(View.VISIBLE);
        loadingView.postDelayed(loadingTimeout, LOADING_TIMEOUT_MS);
    }

    private void hideLoading() {
        loadingView.removeCallbacks(loadingTimeout);
        loadingView.animate().cancel();
        loadingView.animate()
            .alpha(0f)
            .setDuration(140)
            .withEndAction(() -> loadingView.setVisibility(View.GONE))
            .start();
    }

    private boolean isLocalPage(String url) {
        if (url == null) return false;
        if (origin != null) return url.startsWith(origin);
        return url.startsWith("file:///android_asset/");
    }

    private void rememberRoute(String url) {
        if (origin == null || url == null || !url.startsWith(origin)) return;
        String path = url.substring(origin.length());
        if (path.isEmpty()) path = "/";
        if (!path.startsWith("/") || path.startsWith("//")) return;
        if (path.startsWith("/servers") || path.startsWith("/assets/") || path.startsWith("/icons/")
            || path.startsWith("/api/") || path.startsWith("/ws/") || path.startsWith("/static/")
            || path.startsWith("/docs") || path.startsWith("/redoc")
            || path.equals("/sw.js") || path.equals("/favicon.ico") || path.equals("/manifest.webmanifest")) {
            return;
        }
        prefs().edit().putString(ROUTE_KEY, path).apply();
    }

    private String lastRoute() {
        String route = prefs().getString(ROUTE_KEY, "/");
        if (route == null || route.isEmpty() || !route.startsWith("/") || route.startsWith("//")) return "/";
        if (route.startsWith("/servers") || route.startsWith("/assets/") || route.startsWith("/icons/")
            || route.startsWith("/api/") || route.startsWith("/ws/") || route.startsWith("/static/")) {
            return "/";
        }
        return route;
    }

    private String lastOkServer() {
        String raw = prefs().getString("last_ok_server", null);
        return LocalServer.normalizeBase(raw);
    }

    private int shellBackground() {
        int mode = getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
        return mode == Configuration.UI_MODE_NIGHT_YES ? 0xFF101412 : 0xFFF4F6F5;
    }

    @SuppressWarnings("deprecation")
    private void applySystemBarColors(int background) {
        boolean dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
            == Configuration.UI_MODE_NIGHT_YES;
        applyUiTheme(dark, background);
    }

    @SuppressWarnings("deprecation")
    private void applyUiTheme(boolean dark, int background) {
        Window window = getWindow();
        window.setStatusBarColor(background);
        window.setNavigationBarColor(background);
        if (Build.VERSION.SDK_INT >= 29) {
            window.setNavigationBarContrastEnforced(false);
        }
        int flags = window.getDecorView().getSystemUiVisibility();
        if (dark) {
            flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
            flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        } else {
            flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
            flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        }
        window.getDecorView().setSystemUiVisibility(flags);
    }

    private int parseColor(String value, int fallback) {
        if (value == null) return fallback;
        String text = value.trim();
        try {
            if (text.startsWith("#")) return Color.parseColor(text);
            if (text.startsWith("rgb")) {
                int open = text.indexOf('(');
                int close = text.indexOf(')');
                if (open >= 0 && close > open) {
                    String[] parts = text.substring(open + 1, close).split(",");
                    if (parts.length >= 3) {
                        int r = Math.round(Float.parseFloat(parts[0].trim()));
                        int g = Math.round(Float.parseFloat(parts[1].trim()));
                        int b = Math.round(Float.parseFloat(parts[2].trim()));
                        return Color.rgb(r, g, b);
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return fallback;
    }

    private void handleCameraRequest(PermissionRequest request) {
        boolean wantsVideo = false;
        for (String resource : request.getResources()) {
            if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(resource)) wantsVideo = true;
        }
        if (!wantsVideo) {
            request.deny();
            return;
        }
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            request.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else {
            pendingCameraRequest = request;
            requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA_REQUEST);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != CAMERA_REQUEST || pendingCameraRequest == null) return;
        if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            pendingCameraRequest.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else {
            pendingCameraRequest.deny();
        }
        pendingCameraRequest = null;
    }

    private boolean wantsImage(String[] accepts) {
        if (accepts == null) return false;
        for (String raw : accepts) {
            if (raw == null) continue;
            for (String part : raw.split(",")) {
                if (part.trim().toLowerCase().startsWith("image/")) return true;
            }
        }
        return false;
    }

    private List<String> collectMimeTypes(WebChromeClient.FileChooserParams params) {
        List<String> result = new ArrayList<>();
        String[] accepts = params == null ? null : params.getAcceptTypes();
        if (accepts == null) return result;
        for (String raw : accepts) {
            if (raw == null) continue;
            for (String part : raw.split(",")) {
                String value = part.trim().toLowerCase();
                if (value.isEmpty() || "*/*".equals(value)) continue;
                if (value.startsWith(".")) {
                    String mapped = mimeForExtension(value);
                    if (mapped != null && !result.contains(mapped)) result.add(mapped);
                } else if (value.contains("/") && !result.contains(value)) {
                    result.add(value);
                }
            }
        }
        return result;
    }

    private String mimeForExtension(String ext) {
        switch (ext) {
            case ".png": return "image/png";
            case ".jpg":
            case ".jpeg": return "image/jpeg";
            case ".gif": return "image/gif";
            case ".webp": return "image/webp";
            case ".csv": return "text/csv";
            case ".txt":
            case ".log":
            case ".lua": return "text/plain";
            case ".json": return "application/json";
            case ".xml": return "text/xml";
            case ".pdf": return "application/pdf";
            case ".zip": return "application/zip";
            case ".apk": return "application/vnd.android.package-archive";
            default: return null;
        }
    }

    private String pickMimeType(List<String> mimes) {
        if (mimes.isEmpty()) return "*/*";
        boolean allImage = true;
        boolean allVideo = true;
        for (String mime : mimes) {
            allImage &= mime.startsWith("image/");
            allVideo &= mime.startsWith("video/");
        }
        if (allImage) return "image/*";
        if (allVideo) return "video/*";
        return "*/*";
    }

    private void openLink(String url) {
        if (url == null || url.isEmpty() || "about:blank".equals(url)) return;
        runOnUiThread(() -> {
            if (origin != null && url.startsWith(origin)) {
                webView.loadUrl(url);
            } else if (url.startsWith("http://") || url.startsWith("https://")) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                }
            }
        });
    }

    private void handleDownload(String url, String userAgent, String contentDisposition,
                                String mimeType, long contentLength) {
        if (url == null) return;
        // blob:/data: 由 Web 端通过 saveFile 桥接保存
        if (url.startsWith("blob:") || url.startsWith("data:")) return;
        try {
            DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
            String cookie = CookieManager.getInstance().getCookie(url);
            if (cookie != null) request.addRequestHeader("Cookie", cookie);
            if (userAgent != null) request.addRequestHeader("User-Agent", userAgent);
            String name = guessFileName(url, contentDisposition, mimeType);
            request.setTitle(name);
            if (mimeType != null && !mimeType.isEmpty()) request.setMimeType(mimeType);
            request.setNotificationVisibility(
                DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            DownloadManager manager = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            if (manager != null) {
                manager.enqueue(request);
                toastOnUi("正在下载：" + name);
            }
        } catch (Exception e) {
            toastOnUi("下载失败");
        }
    }

    private String guessFileName(String url, String contentDisposition, String mimeType) {
        String name = null;
        if (contentDisposition != null) {
            Matcher matcher = Pattern
                .compile("filename\\*?=(?:UTF-8'')?\"?([^\";]+)\"?", Pattern.CASE_INSENSITIVE)
                .matcher(contentDisposition);
            if (matcher.find()) {
                String raw = matcher.group(1);
                try {
                    name = URLDecoder.decode(raw, "UTF-8");
                } catch (Exception ignored) {
                    name = raw;
                }
            }
        }
        if (name == null || name.isEmpty()) {
            name = Uri.parse(url).getLastPathSegment();
        }
        if (name == null || name.isEmpty()) {
            String ext = android.webkit.MimeTypeMap.getSingleton()
                .getExtensionFromMimeType(mimeType);
            name = "download" + (ext == null ? "" : "." + ext);
        }
        return sanitizeName(name);
    }

    private String sanitizeName(String name) {
        if (name == null) return "download";
        String cleaned = name.replaceAll("[\\\\/:*?\"<>|\\r\\n]", "_").trim();
        return cleaned.isEmpty() ? "download" : cleaned;
    }

    private void saveToDownloads(String name, String mime, byte[] data) {
        String type = (mime == null || mime.isEmpty()) ? "application/octet-stream" : mime;
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                ContentValues values = new ContentValues();
                values.put(MediaStore.Downloads.DISPLAY_NAME, name);
                values.put(MediaStore.Downloads.MIME_TYPE, type);
                values.put(MediaStore.Downloads.IS_PENDING, 1);
                Uri uri = getContentResolver()
                    .insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                if (uri == null) throw new IOException("无法创建下载记录");
                try (OutputStream out = getContentResolver().openOutputStream(uri)) {
                    if (out == null) throw new IOException("无法写入下载文件");
                    out.write(data);
                    out.flush();
                }
                values.clear();
                values.put(MediaStore.Downloads.IS_PENDING, 0);
                getContentResolver().update(uri, values, null, null);
                toastOnUi("已保存到下载目录：" + name);
            } else {
                File dir;
                if (checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    == PackageManager.PERMISSION_GRANTED) {
                    dir = Environment.getExternalStoragePublicDirectory(
                        Environment.DIRECTORY_DOWNLOADS);
                } else {
                    requestPermissions(
                        new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, STORAGE_REQUEST);
                    dir = new File(getExternalFilesDir(null), "downloads");
                }
                if (dir == null) dir = getFilesDir();
                if (!dir.exists() && !dir.mkdirs()) throw new IOException("无法创建目录");
                File file = uniqueFile(dir, name);
                try (FileOutputStream out = new FileOutputStream(file)) {
                    out.write(data);
                }
                toastOnUi("已保存：" + file.getAbsolutePath());
            }
        } catch (Exception e) {
            String reason = e.getMessage() == null ? "未知错误" : e.getMessage();
            toastOnUi("保存失败：" + reason);
        }
    }

    private File uniqueFile(File dir, String name) {
        File file = new File(dir, name);
        if (!file.exists()) return file;
        int dot = name.lastIndexOf('.');
        String base = dot > 0 ? name.substring(0, dot) : name;
        String ext = dot > 0 ? name.substring(dot) : "";
        for (int i = 1; i < 1000; i++) {
            File candidate = new File(dir, base + " (" + i + ")" + ext);
            if (!candidate.exists()) return candidate;
        }
        return new File(dir, System.currentTimeMillis() + ext);
    }

    private void postAlert(String title, String body) {
        try {
            NotificationManager manager =
                (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (manager == null) return;
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel channel = new NotificationChannel(
                    ALERT_CHANNEL, "通知提醒", NotificationManager.IMPORTANCE_DEFAULT);
                channel.setDescription("聊天与广播通知");
                manager.createNotificationChannel(channel);
            }
            if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(
                Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                return;
            }
            Intent intent = new Intent(this, MainActivity.class);
            intent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            PendingIntent pending = PendingIntent.getActivity(this, 0, intent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, ALERT_CHANNEL)
                : new Notification.Builder(this);
            builder.setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setAutoCancel(true)
                .setContentIntent(pending);
            manager.notify((int) (SystemClock.uptimeMillis() & 0x7FFFFFFF), builder.build());
        } catch (Exception ignored) {
        }
    }

    private void toastOnUi(String text) {
        runOnUiThread(() ->
            Toast.makeText(getApplicationContext(), text, Toast.LENGTH_SHORT).show());
    }

    /** 进入 App 时检查客户端与前端更新；网络请求全部在后台线程完成。 */
    private void maybeCheckUpdates() {
        if (updateDialogShowing) return;
        long now = SystemClock.uptimeMillis();
        if (now - lastUpdateCheckAt < 60000) return;
        lastUpdateCheckAt = now;
        final String target = server != null ? server.getTarget() : null;
        new Thread(() -> {
            JSONObject apkInfo = null;
            JSONObject webInfo = null;
            try {
                apkInfo = fetchJson(AppUpdater.UPDATE_BASE + "/agvmon/api/update/latest-android.json");
            } catch (Exception ignored) {
            }
            if (target != null) {
                try {
                    webInfo = fetchJson(target + "/api/web/version.json");
                } catch (Exception ignored) {
                }
            }
            final JSONObject apk = apkInfo;
            final JSONObject web = webInfo;
            runOnUiThread(() -> showUpdatePrompt(apk, web));
        }, "launch-update-check").start();
    }

    private JSONObject fetchJson(String url) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(url).openConnection();
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(5000);
            connection.setRequestProperty("Accept", "application/json");
            int code = connection.getResponseCode();
            if (code >= 400) return null;
            try (InputStream in = connection.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buffer = new byte[4096];
                int n;
                while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
                return new JSONObject(out.toString("UTF-8"));
            }
        } catch (Exception e) {
            return null;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private void showUpdatePrompt(JSONObject apkInfo, JSONObject webInfo) {
        if (isFinishing() || updateDialogShowing) return;
        JSONObject chosen = null;
        boolean apkUpdate = false;

        if (apkInfo != null) {
            int remoteCode = apkInfo.optInt("version_code", 0);
            String remoteName = apkInfo.optString("version", "");
            boolean newer = remoteCode > 0
                ? remoteCode > AppUpdater.currentVersionCode(this)
                : (!remoteName.isEmpty()
                    && remoteName.compareTo(AppUpdater.currentVersionName(this)) > 0);
            if (newer) {
                chosen = apkInfo;
                apkUpdate = true;
            }
        }
        if (chosen == null && webInfo != null) {
            String remote = webInfo.optString("version", "");
            if (!remote.isEmpty() && remote.compareTo(WebUpdater.currentVersion(this)) > 0) {
                chosen = webInfo;
            }
        }
        if (chosen == null) return;

        final JSONObject info = chosen;
        final boolean isApk = apkUpdate;
        String version = info.optString("version", "");
        updateDialogShowing = true;
        new AlertDialog.Builder(this)
            .setTitle(isApk ? "发现新的客户端版本" : "发现新的前端版本")
            .setMessage("新版本 " + (version.isEmpty() ? "" : version + " ") + "已就绪，前往下载？")
            .setPositiveButton("前往下载", (dialog, which) -> {
                updateDialogShowing = false;
                startUpdateDownload(info, isApk);
            })
            .setNegativeButton("稍后", (dialog, which) -> updateDialogShowing = false)
            .setOnCancelListener(dialog -> updateDialogShowing = false)
            .show();
    }

    private void startUpdateDownload(JSONObject info, boolean isApk) {
        if (isApk) {
            String name = info.optString("url", info.optString("apk", ""));
            if (name.isEmpty()) return;
            String apkUrl = name.startsWith("http://") || name.startsWith("https://")
                ? name
                : AppUpdater.UPDATE_BASE + "/agvmon/api/update/download/" + name;
            toastOnUi("开始下载客户端更新…");
            AppUpdater.apply(this, info.optInt("version_code", 0), apkUrl, info.optString("sha256", ""));
            return;
        }
        String target = server != null ? server.getTarget() : null;
        if (target == null) {
            String url = serversUrl();
            if (url != null) {
                showLoading();
                webView.loadUrl(url);
            }
            return;
        }
        String zip = info.optString("zip", "agvmon-web.zip");
        String zipUrl = (zip.startsWith("http://") || zip.startsWith("https://"))
            ? zip
            : target + "/api/web/" + zip;
        toastOnUi("开始下载前端更新…");
        WebUpdater.apply(this, info.optString("version"), zipUrl, info.optString("sha256", ""));
        watchWebUpdate();
    }

    private void watchWebUpdate() {
        webView.postDelayed(new Runnable() {
            int tries = 0;

            @Override
            public void run() {
                String status = WebUpdater.status();
                if (status.startsWith("done:")) {
                    toastOnUi("前端已更新，正在重新加载");
                    showLoading();
                    webView.reload();
                    return;
                }
                if (status.startsWith("error:")) {
                    toastOnUi("前端更新失败：" + status.substring(6));
                    return;
                }
                if (tries++ >= 240) return;
                webView.postDelayed(this, 500);
            }
        }, 500);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != FILE_CHOOSER_REQUEST) return;
        Uri[] result = null;
        if (resultCode == RESULT_OK) {
            if (data != null) {
                ClipData clip = data.getClipData();
                if (clip != null) {
                    result = new Uri[clip.getItemCount()];
                    for (int i = 0; i < clip.getItemCount(); i++) {
                        result[i] = clip.getItemAt(i).getUri();
                    }
                } else if (data.getData() != null) {
                    result = new Uri[]{data.getData()};
                }
            }
            if (result == null && cameraCaptureUri != null) {
                result = new Uri[]{cameraCaptureUri};
            }
        }
        ValueCallback<Uri[]> callback = fileChooserCallback;
        fileChooserCallback = null;
        cameraCaptureUri = null;
        if (callback != null) callback.onReceiveValue(result);
    }

    private String webViewVersion() {
        try {
            String ua = webView.getSettings().getUserAgentString();
            Matcher matcher = Pattern.compile("Chrome/([\\d.]+)").matcher(ua);
            if (matcher.find()) return "Chrome " + matcher.group(1);
            return ua;
        } catch (Exception e) {
            return "";
        }
    }

    private String buildUserAgent(String defaultUa) {
        String chrome = "";
        if (defaultUa != null) {
            Matcher matcher = Pattern.compile("Chrome/([\\d.]+)").matcher(defaultUa);
            if (matcher.find()) chrome = matcher.group(1);
        }
        String appName = "";
        try {
            CharSequence label = getApplicationInfo().loadLabel(getPackageManager());
            if (label != null) appName = label.toString().trim();
        } catch (Exception ignored) {
        }
        if (appName.isEmpty()) appName = "AGVmon";
        String version = AppUpdater.currentVersionName(this);
        StringBuilder ua = new StringBuilder();
        ua.append(appName).append('/').append(version.isEmpty() ? "unknown" : version);
        if (!chrome.isEmpty()) ua.append(" Chrome/").append(chrome);
        return ua.toString();
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
    }

    /** 旧前端可能传相对路径：补成绝对地址（WebUpdater 只接受 http/https）。 */
    private String absoluteUrl(String url) {
        if (url == null || url.startsWith("http://") || url.startsWith("https://")) return url;
        if (!url.startsWith("/")) return url;
        String base = server != null ? server.getTarget() : null;
        if (base == null) base = origin;
        return base == null ? url : base + url;
    }

    public class ShellBridge {

        @JavascriptInterface
        public boolean setServer(String url) {
            if (server == null) return false;
            String normalized = LocalServer.normalizeBase(url);
            if (normalized == null) return false;
            server.setTarget(normalized);
            return true;
        }

        @JavascriptInterface
        public void openApp() {
            runOnUiThread(() -> {
                if (origin == null) return;
                String target = server != null ? server.getTarget() : null;
                if (target != null) prefs().edit().putString("last_ok_server", target).apply();
                showLoading();
                clearHistoryOnFinish = true;
                webView.loadUrl(origin + lastRoute());
                maybeCheckUpdates();
            });
        }

        @JavascriptInterface
        public void openUrl(String url) {
            if (url == null) return;
            if (!url.startsWith("http://") && !url.startsWith("https://")) return;
            runOnUiThread(() -> webView.loadUrl(url));
        }

        /** 下拉刷新：重新加载当前页面（保留当前路由）。 */
        @JavascriptInterface
        public void refreshPage() {
            runOnUiThread(() -> {
                if (webView == null) return;
                showLoading();
                webView.reload();
            });
        }

        @JavascriptInterface
        public void showServers() {
            runOnUiThread(() -> {
                String url = serversUrl();
                if (url == null) return;
                showLoading();
                webView.loadUrl(url);
            });
        }

        // 兼容旧前端包：切服务器统一走 showServers
        @JavascriptInterface
        public void showLauncher() {
            showServers();
        }

        @JavascriptInterface
        public String getServer() {
            String target = server != null ? server.getTarget() : null;
            return target == null ? "" : target;
        }

        @JavascriptInterface
        public String getState() {
            return prefs().getString(STATE_KEY, "");
        }

        @JavascriptInterface
        public void setState(String json) {
            prefs().edit().putString(STATE_KEY, json == null ? "" : json).apply();
        }

        @JavascriptInterface
        public String getWebVersion() {
            return WebUpdater.currentVersion(MainActivity.this);
        }

        @JavascriptInterface
        public void applyWebUpdate(String version, String zipUrl, String sha256) {
            WebUpdater.apply(MainActivity.this, version, absoluteUrl(zipUrl), sha256);
        }

        @JavascriptInterface
        public String getUpdateStatus() {
            return WebUpdater.status();
        }

        @JavascriptInterface
        public String getAppVersionName() {
            return AppUpdater.currentVersionName(MainActivity.this);
        }

        @JavascriptInterface
        public int getAppVersionCode() {
            return AppUpdater.currentVersionCode(MainActivity.this);
        }

        @JavascriptInterface
        public void applyApkUpdate(int versionCode, String apkUrl, String sha256) {
            AppUpdater.apply(MainActivity.this, versionCode, apkUrl, sha256);
        }

        @JavascriptInterface
        public String getApkUpdateStatus() {
            return AppUpdater.status();
        }

        @JavascriptInterface
        public void checkApkUpdate() {
            AppUpdater.check();
        }

        @JavascriptInterface
        public String getApkCheckStatus() {
            return AppUpdater.checkStatus();
        }

        @JavascriptInterface
        public String getApkManifest() {
            return AppUpdater.manifest();
        }

        @JavascriptInterface
        public String getApkUpdateBase() {
            return AppUpdater.UPDATE_BASE;
        }

        @JavascriptInterface
        public String getDeviceInfo() {
            try {
                org.json.JSONObject json = new org.json.JSONObject();
                json.put("isApp", true);
                json.put("packageName", getPackageName());
                json.put("versionName", AppUpdater.currentVersionName(MainActivity.this));
                json.put("versionCode", AppUpdater.currentVersionCode(MainActivity.this));
                json.put("manufacturer", Build.MANUFACTURER);
                json.put("brand", Build.BRAND);
                json.put("model", Build.MODEL);
                json.put("device", Build.DEVICE);
                json.put("androidVersion", Build.VERSION.RELEASE);
                json.put("sdkInt", Build.VERSION.SDK_INT);
                if (Build.SUPPORTED_ABIS.length > 0) {
                    json.put("abi", Build.SUPPORTED_ABIS[0]);
                }
                android.util.DisplayMetrics metrics = getResources().getDisplayMetrics();
                json.put("screenWidth", metrics.widthPixels);
                json.put("screenHeight", metrics.heightPixels);
                json.put("density", Math.round(metrics.density * 100) / 100.0);
                json.put("language", java.util.Locale.getDefault().toString());
                json.put("webViewVersion", webViewVersion());
                json.put("webVersion", WebUpdater.currentVersion(MainActivity.this));
                String target = server != null ? server.getTarget() : null;
                if (target != null) json.put("server", target);
                if (origin != null) json.put("localOrigin", origin);
                return json.toString();
            } catch (Exception e) {
                return "{}";
            }
        }

        @JavascriptInterface
        public void setUiTheme(boolean dark, String color) {
            final int background = parseColor(color, dark ? 0xFF1E1F22 : 0xFFFBFBFD);
            runOnUiThread(() -> applyUiTheme(dark, background));
        }

        @JavascriptInterface
        public void toast(String text, int durationMs) {
            if (text == null) return;
            final String message = text.trim();
            if (message.isEmpty()) return;
            final int length = durationMs > 2500 ? Toast.LENGTH_LONG : Toast.LENGTH_SHORT;
            runOnUiThread(() ->
                Toast.makeText(getApplicationContext(), message, length).show());
        }

        @JavascriptInterface
        public void vibrate(int durationMs) {
            final int ms = durationMs > 0 ? durationMs : 50;
            try {
                Vibrator vibrator = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
                if (vibrator == null || !vibrator.hasVibrator()) return;
                if (Build.VERSION.SDK_INT >= 26) {
                    vibrator.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE));
                } else {
                    //noinspection deprecation
                    vibrator.vibrate(ms);
                }
            } catch (Exception ignored) {
            }
        }

        @JavascriptInterface
        public void notify(String title, String body) {
            final String safeTitle = (title == null || title.trim().isEmpty()) ? "AGVmon" : title;
            final String safeBody = body == null ? "" : body;
            runOnUiThread(() -> postAlert(safeTitle, safeBody));
        }

        @JavascriptInterface
        public void saveFile(String name, String mime, String base64) {
            if (name == null || base64 == null) return;
            final String fileName = sanitizeName(name);
            try {
                final byte[] data = Base64.decode(base64, Base64.DEFAULT);
                new Thread(() -> saveToDownloads(fileName, mime, data)).start();
            } catch (Exception e) {
                toastOnUi("保存失败：文件数据无效");
            }
        }

        @JavascriptInterface
        public void openBatterySettings() {
            runOnUiThread(() -> {
                try {
                    Intent intent = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
                    intent.setData(Uri.parse("package:" + getPackageName()));
                    startActivity(intent);
                } catch (Exception e) {
                    try {
                        Intent fallback = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
                        fallback.setData(Uri.parse("package:" + getPackageName()));
                        startActivity(fallback);
                    } catch (Exception ignored) {
                    }
                }
            });
        }
    }

    @Override
    public void onBackPressed() {
        handleBack();
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (event.getKeyCode() == KeyEvent.KEYCODE_BACK) {
            if (event.getAction() == KeyEvent.ACTION_UP) handleBack();
            return true;
        }
        return super.dispatchKeyEvent(event);
    }

    private void handleBack() {
        long now = SystemClock.uptimeMillis();
        if (now - lastBackAt < 400) return;
        lastBackAt = now;
        if (webView == null) {
            finish();
            return;
        }
        // 正常回退网页历史；退到底后再按返回才退出 App
        if (webView.canGoBack()) {
            webView.goBack();
            return;
        }
        finish();
    }

    private String serversUrl() {
        return origin != null ? origin + SERVER_PATH : null;
    }

    @Override
    protected void onPause() {
        rememberRoute(webView.getUrl());
        String current = webView.getUrl();
        if (origin != null && current != null && current.startsWith(origin)
            && !current.contains(SERVER_PATH)) {
            // 退到后台时用前台服务保持进程和连接，减少被系统回收
            try {
                startForegroundService(new Intent(this, KeepAliveService.class));
            } catch (Exception ignored) {
            }
        }
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        stopService(new Intent(this, KeepAliveService.class));
        maybeCheckUpdates();
    }

    @Override
    protected void onDestroy() {
        stopService(new Intent(this, KeepAliveService.class));
        super.onDestroy();
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        int background = shellBackground();
        getWindow().setBackgroundDrawable(new ColorDrawable(background));
        webView.setBackgroundColor(background);
        loadingView.setBackgroundColor(background);
    }
}