import com.agvmon.app.LocalServer;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

public final class LocalServerTest {

    public static void main(String[] args) throws Exception {
        Path launcher = Paths.get("assets", "www");
        Path app = Paths.get("assets", "app");
        String target = args.length > 0 ? args[0] : "http://127.0.0.2:18000";

        LocalServer server = new LocalServer("127.0.0.2", 18765, files(launcher), files(app));
        server.setTarget(target);
        server.start();
        System.out.println("listening " + server.getOrigin() + " -> " + target);
        Thread.sleep(600_000);
    }

    private static LocalServer.Content files(Path root) {
        return new LocalServer.Content() {
            @Override
            public boolean exists(String path) {
                return Files.isRegularFile(root.resolve(path));
            }

            @Override
            public InputStream open(String path) throws IOException {
                return Files.newInputStream(root.resolve(path));
            }
        };
    }
}