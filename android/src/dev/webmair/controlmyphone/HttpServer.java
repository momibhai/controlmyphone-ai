package dev.webmair.controlmyphone;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/** Very small HTTP/1.1 server: one request per connection, no dependencies. */
public class HttpServer {

    public static class Request {
        public String method = "GET";
        public String path = "/";
        public final Map<String, String> query = new HashMap<>();
        public final Map<String, String> headers = new HashMap<>();
        public byte[] body = new byte[0];
        public String remote = "";

        public String bodyText() { return new String(body, StandardCharsets.UTF_8); }
    }

    public static class Response {
        public int status = 200;
        public String type = "application/json";
        public byte[] body = new byte[0];

        public static Response json(int status, String json) {
            Response r = new Response();
            r.status = status;
            r.body = json.getBytes(StandardCharsets.UTF_8);
            return r;
        }

        public static Response bytes(String type, byte[] data) {
            Response r = new Response();
            r.type = type;
            r.body = data;
            return r;
        }
    }

    public interface Handler { Response handle(Request req) throws Exception; }

    private final Handler handler;
    private ServerSocket socket;
    private volatile boolean running;
    public int port;

    public HttpServer(Handler handler) { this.handler = handler; }

    public int start(int firstPort) throws IOException {
        IOException last = null;
        for (int p = firstPort; p < firstPort + 20; p++) {
            try {
                ServerSocket s = new ServerSocket();
                s.setReuseAddress(true);
                s.bind(new InetSocketAddress(p));
                socket = s;
                port = p;
                break;
            } catch (IOException e) { last = e; }
        }
        if (socket == null) throw last;
        running = true;
        Thread t = new Thread(this::acceptLoop, "pb-http");
        t.setDaemon(true);
        t.start();
        return port;
    }

    public void stop() {
        running = false;
        try { if (socket != null) socket.close(); } catch (IOException ignored) { }
    }

    private void acceptLoop() {
        while (running) {
            try {
                Socket client = socket.accept();
                Thread t = new Thread(() -> serve(client), "pb-conn");
                t.setDaemon(true);
                t.start();
            } catch (IOException e) {
                if (!running) return;
            }
        }
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') buf.write(c);
            if (buf.size() > 16384) throw new IOException("header too long");
        }
        if (c == -1 && buf.size() == 0) return null;
        return buf.toString("UTF-8");
    }

    private void serve(Socket client) {
        try (Socket s = client) {
            s.setSoTimeout(120000);
            InputStream in = s.getInputStream();
            String line = readLine(in);
            if (line == null) return;
            String[] parts = line.split(" ");
            Request req = new Request();
            req.remote = s.getInetAddress().getHostAddress();
            req.method = parts.length > 0 ? parts[0] : "GET";
            String target = parts.length > 1 ? parts[1] : "/";
            int q = target.indexOf('?');
            req.path = q >= 0 ? target.substring(0, q) : target;
            if (q >= 0) {
                for (String kv : target.substring(q + 1).split("&")) {
                    if (kv.isEmpty()) continue;
                    int eq = kv.indexOf('=');
                    String k = URLDecoder.decode(eq >= 0 ? kv.substring(0, eq) : kv, "UTF-8");
                    String v = eq >= 0 ? URLDecoder.decode(kv.substring(eq + 1), "UTF-8") : "";
                    req.query.put(k, v);
                }
            }
            String h;
            while ((h = readLine(in)) != null && !h.isEmpty()) {
                int c = h.indexOf(':');
                if (c > 0) req.headers.put(h.substring(0, c).trim().toLowerCase(Locale.ROOT), h.substring(c + 1).trim());
            }
            int len = 0;
            try { len = Integer.parseInt(req.headers.getOrDefault("content-length", "0")); } catch (NumberFormatException ignored) { }
            if (len > 64 * 1024 * 1024) len = 0;
            byte[] body = new byte[len];
            int read = 0;
            while (read < len) {
                int n = in.read(body, read, len - read);
                if (n < 0) break;
                read += n;
            }
            req.body = body;

            Response res;
            try {
                res = handler.handle(req);
            } catch (Exception e) {
                res = Response.json(500, "{\"error\":" + Json.quote(String.valueOf(e.getMessage())) + "}");
            }
            OutputStream out = s.getOutputStream();
            String head = "HTTP/1.1 " + res.status + " OK\r\nContent-Type: " + res.type
                    + "\r\nContent-Length: " + res.body.length + "\r\nConnection: close\r\n\r\n";
            out.write(head.getBytes(StandardCharsets.UTF_8));
            out.write(res.body);
            out.flush();
        } catch (IOException ignored) { }
    }
}
