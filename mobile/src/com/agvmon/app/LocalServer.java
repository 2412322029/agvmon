package com.agvmon.app;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URL;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLSocketFactory;

/**
 * Loopback HTTP server for the bundled web app.
 *
 * Static files come from the app (OTA directory or bundled assets); /api, /ws
 * and /static are forwarded to the server selected in the launcher, so the
 * frontend can keep using relative URLs unchanged.
 */
public class LocalServer {

    public interface Content {
        boolean exists(String path);

        InputStream open(String path) throws IOException;
    }

    private static final String NOOP_SW =
        "self.addEventListener('install',function(e){self.skipWaiting()});" +
        "self.addEventListener('activate',function(e){e.waitUntil(self.registration.unregister())});";

    private final ServerSocket serverSocket;
    private final ExecutorService pool = Executors.newCachedThreadPool();
    private final Content app;
    private final String bindAddress;
    private volatile String targetBase;

    public LocalServer(String bindAddress, int port, Content app) throws IOException {
        this.bindAddress = bindAddress;
        this.app = app;
        this.serverSocket = new ServerSocket();
        this.serverSocket.setReuseAddress(true);
        this.serverSocket.bind(new InetSocketAddress(InetAddress.getByName(bindAddress), port));
    }

    public int getPort() {
        return serverSocket.getLocalPort();
    }

    public String getOrigin() {
        return "http://" + bindAddress + ":" + getPort();
    }

    public void setTarget(String url) {
        this.targetBase = normalizeBase(url);
    }

    public String getTarget() {
        return targetBase;
    }

    public void start() {
        pool.execute(this::acceptLoop);
    }

    public void stop() {
        closeQuietly(serverSocket);
        pool.shutdownNow();
    }

    public static String normalizeBase(String url) {
        if (url == null) return null;
        String value = url.trim();
        if (value.isEmpty()) return null;
        if (!value.startsWith("http://") && !value.startsWith("https://")) value = "http://" + value;
        while (value.endsWith("/")) value = value.substring(0, value.length() - 1);
        try {
            URI uri = new URI(value);
            if (uri.getHost() == null) return null;
            if (!"http".equalsIgnoreCase(uri.getScheme()) && !"https".equalsIgnoreCase(uri.getScheme())) return null;
            return value;
        } catch (URISyntaxException e) {
            return null;
        }
    }

    private void acceptLoop() {
        while (!serverSocket.isClosed()) {
            try {
                Socket socket = serverSocket.accept();
                pool.execute(() -> handle(socket));
            } catch (IOException e) {
                if (serverSocket.isClosed()) return;
            }
        }
    }

    private void handle(Socket socket) {
        try {
            socket.setSoTimeout(30000);
            InputStream in = socket.getInputStream();
            Request request = readRequest(in);
            if (request == null) return;
            if (isWebSocket(request)) {
                socket.setSoTimeout(0);
                proxyWebSocket(socket, request);
            } else {
                route(socket, request, in);
            }
        } catch (Exception ignored) {
        } finally {
            closeQuietly(socket);
        }
    }

    private void route(Socket socket, Request request, InputStream in) throws IOException {
        String path = request.path.isEmpty() ? "/" : request.path;

        if (path.equals("/sw.js")) {
            serveBytes(socket, request, "application/javascript; charset=utf-8", NOOP_SW.getBytes(StandardCharsets.UTF_8), "no-store");
            return;
        }
        if (isProxyPath(path)) {
            proxyHttp(socket, request, in);
            return;
        }

        String relative = path.startsWith("/") ? path.substring(1) : path;
        if (!relative.isEmpty() && app.exists(relative)) {
            serve(socket, request, app, relative, false);
            return;
        }
        if (!hasExtension(path) && app.exists("index.html")) {
            serve(socket, request, app, "index.html", true);
            return;
        }
        if (path.startsWith("/assets/") || path.startsWith("/icons/")) {
            respond(socket, request, 404, "text/plain; charset=utf-8", "Not found".getBytes(StandardCharsets.UTF_8));
            return;
        }
        proxyHttp(socket, request, in);
    }

    private static boolean isProxyPath(String path) {
        return path.equals("/api") || path.startsWith("/api/")
            || path.equals("/ws") || path.startsWith("/ws/")
            || path.equals("/static") || path.startsWith("/static/")
            || path.equals("/docs") || path.startsWith("/docs/")
            || path.equals("/redoc") || path.equals("/openapi.json");
    }

    private void serve(Socket socket, Request request, Content content, String path, boolean noStore) throws IOException {
        InputStream stream;
        try {
            stream = content.open(path);
        } catch (IOException e) {
            respond(socket, request, 404, "text/plain; charset=utf-8", "Not found".getBytes(StandardCharsets.UTF_8));
            return;
        }
        try {
            OutputStream out = socket.getOutputStream();
            write(out, "HTTP/1.1 200 OK\r\n");
            write(out, "Content-Type: " + mimeType(path) + "\r\n");
            write(out, "Cache-Control: " + (noStore ? "no-store" : "no-cache") + "\r\n");
            if (stream instanceof FileInputStream) {
                long length = ((FileInputStream) stream).getChannel().size();
                write(out, "Content-Length: " + length + "\r\n");
            }
            write(out, "Connection: close\r\n\r\n");
            if (!"HEAD".equalsIgnoreCase(request.method)) copy(stream, out);
            out.flush();
        } finally {
            closeQuietly(stream);
        }
    }

    private void serveBytes(Socket socket, Request request, String type, byte[] body, String cache) throws IOException {
        OutputStream out = socket.getOutputStream();
        write(out, "HTTP/1.1 200 OK\r\n");
        write(out, "Content-Type: " + type + "\r\n");
        write(out, "Content-Length: " + body.length + "\r\n");
        write(out, "Cache-Control: " + cache + "\r\n");
        write(out, "Connection: close\r\n\r\n");
        if (!"HEAD".equalsIgnoreCase(request.method)) out.write(body);
        out.flush();
    }

    private void respond(Socket socket, Request request, int code, String type, byte[] body) throws IOException {
        OutputStream out = socket.getOutputStream();
        write(out, "HTTP/1.1 " + code + " " + reason(code) + "\r\n");
        write(out, "Content-Type: " + type + "\r\n");
        write(out, "Content-Length: " + body.length + "\r\n");
        write(out, "Cache-Control: no-store\r\n");
        write(out, "Connection: close\r\n\r\n");
        if (!"HEAD".equalsIgnoreCase(request.method)) out.write(body);
        out.flush();
    }

    private void proxyHttp(Socket client, Request request, InputStream in) throws IOException {
        String base = targetBase;
        if (base == null) {
            respond(client, request, 503, "text/plain; charset=utf-8", "未选择服务器".getBytes(StandardCharsets.UTF_8));
            return;
        }
        HttpURLConnection connection = null;
        try {
            URL url = new URL(join(base, request.target));
            connection = (HttpURLConnection) url.openConnection();
            connection.setRequestMethod(request.method);
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(120000);
            boolean hasBody = request.contentLength > 0 || request.chunked;
            connection.setDoOutput(hasBody);

            for (Map.Entry<String, String> header : request.headers.entrySet()) {
                String name = header.getKey();
                if (name.equals("host") || name.equals("connection") || name.equals("content-length")
                    || name.equals("transfer-encoding") || name.equals("accept-encoding")
                    || name.equals("proxy-connection") || name.equals("expect")) {
                    continue;
                }
                connection.setRequestProperty(name, header.getValue());
            }
            connection.setRequestProperty("Accept-Encoding", "identity");

            if (hasBody) {
                String expect = request.headers.get("expect");
                if (expect != null && expect.toLowerCase(Locale.US).contains("100-continue")) {
                    OutputStream interim = client.getOutputStream();
                    write(interim, "HTTP/1.1 100 Continue\r\n\r\n");
                    interim.flush();
                }
                OutputStream out = connection.getOutputStream();
                try {
                    if (request.chunked) copyChunked(in, out);
                    else copyN(in, out, request.contentLength);
                    out.flush();
                } finally {
                    closeQuietly(out);
                }
            }

            int code = connection.getResponseCode();
            OutputStream out = client.getOutputStream();
            String message = connection.getResponseMessage();
            write(out, "HTTP/1.1 " + code + (message == null || message.isEmpty() ? "" : " " + message) + "\r\n");
            for (Map.Entry<String, List<String>> entry : connection.getHeaderFields().entrySet()) {
                String name = entry.getKey();
                if (name == null) continue;
                String lower = name.toLowerCase(Locale.US);
                if (lower.equals("connection") || lower.equals("transfer-encoding") || lower.equals("content-length")
                    || lower.equals("keep-alive")) {
                    continue;
                }
                for (String value : entry.getValue()) {
                    write(out, name + ": " + value + "\r\n");
                }
            }
            long length = connection.getContentLengthLong();
            if (length >= 0) write(out, "Content-Length: " + length + "\r\n");
            write(out, "Connection: close\r\n\r\n");

            if (!"HEAD".equalsIgnoreCase(request.method)) {
                InputStream body = null;
                try {
                    body = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
                } catch (IOException e) {
                    body = connection.getErrorStream();
                }
                if (body != null) copy(body, out);
            }
            out.flush();
        } catch (Exception e) {
            try {
                respond(client, request, 502, "text/plain; charset=utf-8", "代理失败".getBytes(StandardCharsets.UTF_8));
            } catch (IOException ignored) {
            }
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private static boolean isWebSocket(Request request) {
        String upgrade = request.headers.get("upgrade");
        return upgrade != null && upgrade.toLowerCase(Locale.US).contains("websocket");
    }

    private void proxyWebSocket(Socket client, Request request) {
        String base = targetBase;
        if (base == null) {
            try {
                respond(client, request, 503, "text/plain; charset=utf-8", "未选择服务器".getBytes(StandardCharsets.UTF_8));
            } catch (IOException ignored) {
            }
            return;
        }
        URI uri;
        try {
            uri = new URI(base);
        } catch (URISyntaxException e) {
            return;
        }
        String host = uri.getHost();
        boolean tls = "https".equalsIgnoreCase(uri.getScheme());
        int port = uri.getPort() > 0 ? uri.getPort() : (tls ? 443 : 80);
        Socket upstream = null;
        try {
            upstream = tls ? SSLSocketFactory.getDefault().createSocket() : new Socket();
            upstream.connect(new InetSocketAddress(host, port), 5000);
            upstream.setSoTimeout(0);

            String target = joinPath(uri.getPath(), request.target);
            StringBuilder head = new StringBuilder();
            head.append(request.method).append(' ').append(target).append(" HTTP/1.1\r\n");
            head.append("Host: ").append(host);
            if (port != (tls ? 443 : 80)) head.append(':').append(port);
            head.append("\r\n");
            for (Map.Entry<String, String> header : request.headers.entrySet()) {
                String name = header.getKey();
                if (name.equals("host") || name.equals("proxy-connection") || name.equals("content-length")) continue;
                head.append(name).append(": ").append(header.getValue()).append("\r\n");
            }
            head.append("\r\n");

            OutputStream out = upstream.getOutputStream();
            out.write(head.toString().getBytes(StandardCharsets.ISO_8859_1));
            out.flush();

            final Socket up = upstream;
            Thread reader = new Thread(() -> pipe(up, client), "ws-upstream");
            reader.setDaemon(true);
            reader.start();
            pipe(client, upstream);
        } catch (Exception e) {
            closeQuietly(upstream);
            closeQuietly(client);
        }
    }

    private static void pipe(Socket from, Socket to) {
        try {
            InputStream in = from.getInputStream();
            OutputStream out = to.getOutputStream();
            byte[] buffer = new byte[8192];
            int n;
            while ((n = in.read(buffer)) != -1) {
                out.write(buffer, 0, n);
                out.flush();
            }
        } catch (IOException ignored) {
        } finally {
            closeQuietly(from);
            closeQuietly(to);
        }
    }

    private static Request readRequest(InputStream in) throws IOException {
        byte[] head = readHead(in);
        if (head == null) return null;
        String text = new String(head, StandardCharsets.ISO_8859_1);
        String[] lines = text.split("\r\n");
        if (lines.length == 0) return null;
        String[] first = lines[0].split(" ");
        if (first.length < 3) return null;

        Request request = new Request();
        request.method = first[0];
        request.target = first[1];
        int query = request.target.indexOf('?');
        String rawPath = query >= 0 ? request.target.substring(0, query) : request.target;
        try {
            request.path = URLDecoder.decode(rawPath.replace("+", "%2B"), "UTF-8");
        } catch (Exception e) {
            request.path = rawPath;
        }

        for (int i = 1; i < lines.length; i++) {
            String line = lines[i];
            int colon = line.indexOf(':');
            if (colon <= 0) continue;
            String name = line.substring(0, colon).trim().toLowerCase(Locale.US);
            String value = line.substring(colon + 1).trim();
            String previous = request.headers.get(name);
            if (previous == null) {
                request.headers.put(name, value);
            } else {
                String separator = name.equals("cookie") ? "; " : ", ";
                request.headers.put(name, previous + separator + value);
            }
        }
        request.chunked = "chunked".equalsIgnoreCase(request.headers.get("transfer-encoding"));
        String length = request.headers.get("content-length");
        if (length != null) {
            try {
                request.contentLength = Long.parseLong(length.trim());
            } catch (NumberFormatException ignored) {
            }
        }
        return request;
    }

    private static byte[] readHead(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream(2048);
        byte[] pattern = {'\r', '\n', '\r', '\n'};
        int matched = 0;
        while (matched < 4) {
            int b = in.read();
            if (b < 0) return out.size() == 0 ? null : out.toByteArray();
            out.write(b);
            if (b == pattern[matched]) matched++;
            else matched = (b == '\r') ? 1 : 0;
            if (out.size() > 64 * 1024) throw new IOException("header too large");
        }
        return out.toByteArray();
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[8192];
        int n;
        while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
    }

    private static void copyN(InputStream in, OutputStream out, long length) throws IOException {
        byte[] buffer = new byte[8192];
        long remaining = length;
        while (remaining > 0) {
            int n = in.read(buffer, 0, (int) Math.min(buffer.length, remaining));
            if (n < 0) break;
            out.write(buffer, 0, n);
            remaining -= n;
        }
    }

    private static void copyChunked(InputStream in, OutputStream out) throws IOException {
        while (true) {
            String line = readAsciiLine(in);
            int semicolon = line.indexOf(';');
            if (semicolon >= 0) line = line.substring(0, semicolon);
            int size;
            try {
                size = Integer.parseInt(line.trim(), 16);
            } catch (NumberFormatException e) {
                throw new IOException("bad chunk size");
            }
            if (size == 0) {
                while (!readAsciiLine(in).isEmpty()) {
                    // skip trailers
                }
                return;
            }
            copyN(in, out, size);
            readAsciiLine(in);
        }
    }

    private static String readAsciiLine(InputStream in) throws IOException {
        StringBuilder line = new StringBuilder();
        int b;
        while ((b = in.read()) != -1) {
            if (b == '\n') break;
            if (b != '\r') line.append((char) b);
        }
        return line.toString();
    }

    private static String join(String base, String target) {
        if (target == null || target.isEmpty()) target = "/";
        if (!target.startsWith("/")) target = "/" + target;
        return base + target;
    }

    private static String joinPath(String basePath, String target) {
        String prefix = basePath == null ? "" : basePath;
        while (prefix.endsWith("/")) prefix = prefix.substring(0, prefix.length() - 1);
        String path = target == null || target.isEmpty() ? "/" : target;
        if (!path.startsWith("/")) path = "/" + path;
        return prefix + path;
    }

    private static boolean hasExtension(String path) {
        int slash = path.lastIndexOf('/');
        return path.indexOf('.', slash + 1) > slash;
    }

    private static String mimeType(String path) {
        String value = path.toLowerCase(Locale.US);
        if (value.endsWith(".html") || value.endsWith(".htm")) return "text/html; charset=utf-8";
        if (value.endsWith(".js") || value.endsWith(".mjs")) return "application/javascript; charset=utf-8";
        if (value.endsWith(".css")) return "text/css; charset=utf-8";
        if (value.endsWith(".json") || value.endsWith(".map")) return "application/json; charset=utf-8";
        if (value.endsWith(".webmanifest")) return "application/manifest+json; charset=utf-8";
        if (value.endsWith(".svg")) return "image/svg+xml";
        if (value.endsWith(".png")) return "image/png";
        if (value.endsWith(".jpg") || value.endsWith(".jpeg")) return "image/jpeg";
        if (value.endsWith(".gif")) return "image/gif";
        if (value.endsWith(".webp")) return "image/webp";
        if (value.endsWith(".ico")) return "image/x-icon";
        if (value.endsWith(".woff")) return "font/woff";
        if (value.endsWith(".woff2")) return "font/woff2";
        if (value.endsWith(".ttf")) return "font/ttf";
        if (value.endsWith(".wasm")) return "application/wasm";
        if (value.endsWith(".txt")) return "text/plain; charset=utf-8";
        return "application/octet-stream";
    }

    private static String reason(int code) {
        switch (code) {
            case 404: return "Not Found";
            case 502: return "Bad Gateway";
            case 503: return "Service Unavailable";
            default: return "Error";
        }
    }

    private static void write(OutputStream out, String text) throws IOException {
        out.write(text.getBytes(StandardCharsets.ISO_8859_1));
    }

    private static void closeQuietly(Closeable closeable) {
        if (closeable == null) return;
        try {
            closeable.close();
        } catch (IOException ignored) {
        }
    }

    private static final class Request {
        String method;
        String target;
        String path;
        final Map<String, String> headers = new LinkedHashMap<>();
        long contentLength = 0;
        boolean chunked = false;
    }
}