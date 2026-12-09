package com.verna.remote;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.provider.OpenableColumns;
import android.os.Bundle;
import android.webkit.*;
import android.net.Uri;
import android.graphics.Color;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.speech.tts.UtteranceProgressListener;
import android.util.Base64;
import android.view.View;
import android.widget.FrameLayout;
import org.json.JSONObject;
import org.json.JSONArray;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.concurrent.*;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;

/** Only packaged UI is loaded. The native HTTP client owns credentials and networking. */
public class MainActivity extends Activity {
    private WebView web;
    private final ExecutorService network = Executors.newFixedThreadPool(4);
    private final Semaphore capacity = new Semaphore(8);
    private volatile Session session = new Session("", "");
    private static final String ORIGIN = "https://verna.local/";
    private static final int FILE_LIMIT = 25 * 1024 * 1024;
    private String pickerCall, saveCall, downloadPath, microphoneCall, monitorCall;
    private PcmRecorder recorder;
    private android.speech.tts.TextToSpeech speech;
    private boolean speechReady;
    private String speechToken;
    private boolean keyboardVisible;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        // Match the page background (style.css: Grafite dark, Papel light) so the
        // bars and the first frame never flash a different color.
        boolean night = (getResources().getConfiguration().uiMode
            & android.content.res.Configuration.UI_MODE_NIGHT_MASK) != android.content.res.Configuration.UI_MODE_NIGHT_NO;
        int surface = night ? Color.rgb(0x18, 0x1b, 0x20) : Color.rgb(0xfa, 0xf9, 0xf6);
        getWindow().setStatusBarColor(surface);
        getWindow().setNavigationBarColor(surface);
        getWindow().setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(surface));
        if (!night) {
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                int light = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                getWindow().getDecorView().post(() -> {
                    android.view.WindowInsetsController controller = getWindow().getInsetsController();
                    if (controller != null) controller.setSystemBarsAppearance(light, light);
                });
            } else {
                getWindow().getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
            }
        }
        web = new WebView(this);
        web.setBackgroundColor(surface);
        FrameLayout host = new FrameLayout(this);
        host.setBackgroundColor(surface);
        host.addView(web, new FrameLayout.LayoutParams(-1, -1));
        setContentView(host);
        // WebView ignores padding for its HTML viewport. Inset its parent instead.
        host.setOnApplyWindowInsetsListener((view, insets) -> {
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(android.view.WindowInsets.Type.systemBars() | android.view.WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                boolean visible = insets.isVisible(android.view.WindowInsets.Type.ime());
                if (keyboardVisible != visible) {
                    keyboardVisible = visible;
                    web.evaluateJavascript("window.mobileKeyboard && window.mobileKeyboard(" + visible + ")", null);
                }
            } else view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(), insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return android.os.Build.VERSION.SDK_INT >= 30 ? android.view.WindowInsets.CONSUMED : insets.consumeSystemWindowInsets();
        });
        host.requestApplyInsets();
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        android.webkit.CookieManager.getInstance().setAcceptCookie(false);
        web.addJavascriptInterface(new Bridge(), "VernaNative");
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String path = uri.getPath();
                if ("https".equals(uri.getScheme()) && "verna.local".equals(uri.getHost()) && path != null &&
                        ("/".equals(path) || path.matches("/[a-z-]+\\.(html|css|js)") ||
                        path.matches("/vendor/[A-Za-z0-9/._-]+\\.(css|js|woff2)") && !path.contains(".."))) {
                    String file = "/".equals(path) ? "index.html" : path.substring(1);
                    try {
                        String mime = file.endsWith("js") ? "application/javascript" : file.endsWith("css") ? "text/css"
                            : file.endsWith("woff2") ? "font/woff2" : "text/html";
                        return new WebResourceResponse(mime, "UTF-8", getAssets().open(file));
                    } catch (IOException ignored) { }
                }
                return new WebResourceResponse("text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
            }
            @Override public void onPageFinished(WebView view, String url) { sendPowerSave(); }
        });
        android.content.IntentFilter power = new android.content.IntentFilter(android.os.PowerManager.ACTION_POWER_SAVE_MODE_CHANGED);
        if (android.os.Build.VERSION.SDK_INT >= 33) registerReceiver(powerReceiver, power, RECEIVER_NOT_EXPORTED);
        else registerReceiver(powerReceiver, power);
        try {
            String encrypted = getPreferences(MODE_PRIVATE).getString("credentials", "");
            if (!encrypted.isEmpty()) {
                JSONObject config = new JSONObject(decrypt(encrypted));
                session = new Session(config.getString("endpoint"), config.getString("token"));
            }
        } catch (Exception ignored) { getPreferences(MODE_PRIVATE).edit().clear().apply(); }
        web.loadUrl(ORIGIN);
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                () -> web.evaluateJavascript("window.mobileBack()", null));
        }
    }

    private javax.crypto.SecretKey key() throws Exception {
        KeyStore keys = KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
        if (!keys.containsAlias("verna-remote")) {
            KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            generator.init(new KeyGenParameterSpec.Builder("verna-remote", KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            generator.generateKey();
        }
        return (javax.crypto.SecretKey) keys.getKey("verna-remote", null);
    }
    private String encrypt(String plain) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.ENCRYPT_MODE, key());
        return Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP) + ":" + Base64.encodeToString(cipher.doFinal(plain.getBytes(StandardCharsets.UTF_8)), Base64.NO_WRAP);
    }
    private String decrypt(String encrypted) throws Exception {
        String[] parts = encrypted.split(":");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
        return new String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), StandardCharsets.UTF_8);
    }
    record Session(String endpoint, String token) {
        HttpURLConnection connection(String method, String path, int timeout) throws IOException {
            if (!path.matches("/v[12]/[a-z-]+(?:\\?[a-zA-Z0-9_%+=&.-]*)?")) throw new IOException("Operação inválida.");
            if (endpoint.isEmpty() || token.isEmpty()) throw new IOException("Conecte seu computador primeiro.");
            HttpURLConnection connection = (HttpURLConnection) new URL(endpoint + path).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(7000); connection.setReadTimeout(timeout);
            connection.setRequestMethod(method);
            connection.setRequestProperty("Authorization", "Bearer " + token);
            return connection;
        }
        JSONObject json(String method, String path, String body) throws Exception {
            HttpURLConnection connection = connection(method, path, path.equals("/v2/voice") ? 180000 : 25000);
            try {
            connection.setRequestProperty("Accept", "application/json");
            if ("POST".equals(method)) {
                connection.setDoOutput(true); connection.setRequestProperty("Content-Type", "application/json");
                try (OutputStream out = connection.getOutputStream()) { out.write(body.getBytes(StandardCharsets.UTF_8)); }
            }
                return readJson(connection);
            } finally { connection.disconnect(); }
        }
    }
    private static final class HttpFailure extends IOException {
        final int status;
        HttpFailure(int status, String message) { super(message); this.status = status; }
    }
    private static JSONObject readJson(HttpURLConnection connection) throws Exception {
            int status = connection.getResponseCode();
            InputStream input = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
            if (input == null) throw new IOException("O computador não respondeu (" + status + ").");
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            try (InputStream in = input) {
                byte[] buffer = new byte[8192]; int count;
                while ((count = in.read(buffer)) != -1) {
                    if (bytes.size() + count > 8 * 1024 * 1024) throw new IOException("Resposta muito grande.");
                    bytes.write(buffer, 0, count);
                }
            }
            JSONObject result = new JSONObject(bytes.toString("UTF-8"));
            if (status < 200 || status >= 300) throw new HttpFailure(status, result.optString("error", "Falha de conexão (" + status + ")."));
            return result;
    }
    private void result(String id, Object data, String error) {
        runOnUiThread(() -> {
            if (!isDestroyed()) web.evaluateJavascript("window.nativeResult(" + JSONObject.quote(id) + "," +
                (data == null ? "null" : data.toString()) + "," + (error == null ? "null" : JSONObject.quote(error)) + ")", null);
        });
    }
    private void job(String id, Callable<Object> operation) {
        if (!capacity.tryAcquire()) { result(id, null, "Aguarde os pedidos anteriores."); return; }
        network.submit(() -> {
            try { result(id, operation.call(), null); }
            catch (HttpFailure error) {
                JSONObject meta = new JSONObject();
                try { meta.put("status", error.status); } catch (Exception ignored) { }
                result(id, meta, error.getMessage());
            }
            catch (Exception error) {
                String message = error instanceof SocketTimeoutException ? "O PC não respondeu. Confira a rede e se a Verna está aberta." : error.getMessage();
                result(id, null, message == null ? "Não foi possível conectar ao computador." : message);
            } finally { capacity.release(); }
        });
    }
    private File stagedFolder() {
        File folder = new File(getFilesDir(), "draft-files");
        if (!folder.isDirectory()) folder.mkdirs();
        return folder;
    }
    private static String fileId() { return java.util.UUID.randomUUID().toString().replace("-", ""); }
    private File staged(String id) throws IOException {
        if (!id.matches("[a-f0-9]{32}")) throw new IOException("Identificador de arquivo inválido.");
        return new File(stagedFolder(), id);
    }
    private JSONObject stage(Uri uri) throws Exception {
        if (!"content".equals(uri.getScheme())) throw new IOException("Use um arquivo do seletor Android.");
        String name = "anexo";
        try (android.database.Cursor cursor = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst() && cursor.getString(0) != null) name = cursor.getString(0);
        }
        return stage(name, getContentResolver().openInputStream(uri));
    }
    private JSONObject stage(String name, InputStream input) throws Exception {
        String id = fileId();
        File file = staged(id);
        try (InputStream source = input; OutputStream out = new FileOutputStream(file)) {
            if (source == null) throw new IOException("Arquivo indisponível.");
            transfer(source, out, FILE_LIMIT);
            if (file.length() == 0) throw new IOException("Arquivo vazio.");
            return new JSONObject().put("id", id).put("name", name).put("size", file.length());
        } catch (Exception error) {
            file.delete();
            throw error;
        }
    }
    private static void transfer(InputStream source, OutputStream out, long limit) throws IOException {
        byte[] buffer = new byte[65536];
        long size = 0;
        for (int count; (count = source.read(buffer)) != -1; ) {
            size += count;
            if (size > limit) throw new IOException("O arquivo excede o limite de tamanho.");
            out.write(buffer, 0, count);
        }
    }
    private JSONObject upload(Session current, int cid, String id, String name, boolean voice) throws Exception {
        File file = staged(id);
        if (!file.isFile()) throw new IOException("Selecione o arquivo novamente.");
        String encoded = java.net.URLEncoder.encode(name, "UTF-8");
        HttpURLConnection connection = current.connection("POST", "/v2/upload?cid=" + cid + "&id=" + id + "&name=" + encoded + (voice ? "&voice=1" : ""), 30000);
        try {
            connection.setDoOutput(true);
            connection.setFixedLengthStreamingMode(file.length());
            connection.setRequestProperty("Content-Type", "application/octet-stream");
            try (InputStream source = new FileInputStream(file); OutputStream out = connection.getOutputStream()) {
                transfer(source, out, FILE_LIMIT);
            }
            return readJson(connection);
        } finally { connection.disconnect(); }
    }
    private void download(String id, Uri target, String path, Session current) {
        job(id, () -> {
            HttpURLConnection connection = current.connection("GET", path, 60000);
            try {
                if (connection.getResponseCode() != 200) readJson(connection);
                try (InputStream source = connection.getInputStream(); OutputStream out = getContentResolver().openOutputStream(target, "wt")) {
                    if (out == null) throw new IOException("Destino indisponível.");
                    transfer(source, out, 100L * 1024 * 1024);
                }
                return new JSONObject().put("saved", true);
            } finally { connection.disconnect(); }
        });
    }
    private void stageClip(String call, ClipData clip, Uri single) {
        job(call, () -> {
            JSONArray files = new JSONArray();
            JSONArray errors = new JSONArray();
            StringBuilder text = new StringBuilder();
            int count = clip == null ? (single == null ? 0 : 1) : Math.min(30, clip.getItemCount());
            for (int i = 0; i < count; i++) {
                ClipData.Item item = clip == null ? null : clip.getItemAt(i);
                Uri uri = item == null ? single : item.getUri();
                if (uri != null) {
                    try { files.put(stage(uri)); }
                    catch (Exception error) { errors.put(error.getMessage() == null ? "Arquivo indisponível." : error.getMessage()); }
                } else if (item.getText() != null && text.length() < 60000) {
                    if (text.length() > 0) text.append('\n');
                    text.append(item.getText(), 0, Math.min(60000 - text.length(), item.getText().length()));
                }
            }
            return new JSONObject().put("files", files).put("text", text.toString()).put("errors", errors);
        });
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        web.evaluateJavascript("window.mobileIntent && window.mobileIntent()", null);
    }
    @SuppressWarnings("deprecation")
    private void receiveIntent(String call) {
        Intent intent = getIntent();
        if (Intent.ACTION_SEND.equals(intent.getAction()) || Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            setIntent(new Intent(this, MainActivity.class));
            ClipData clip = intent.getClipData();
            if (clip == null && Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
                java.util.ArrayList<Uri> uris = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
                if (uris != null && !uris.isEmpty()) {
                    clip = new ClipData("Files", new String[]{"application/octet-stream"}, new ClipData.Item(uris.get(0)));
                    for (int i = 1; i < uris.size(); i++) clip.addItem(new ClipData.Item(uris.get(i)));
                }
            }
            Uri uri = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (clip != null || uri != null) stageClip(call, clip, uri);
            else {
                JSONObject result = new JSONObject();
                try { result.put("text", intent.getStringExtra(Intent.EXTRA_TEXT)); }
                catch (Exception ignored) { }
                result(call, result, null);
            }
        } else {
            String target = intent.getStringExtra("alert_target");
            setIntent(new Intent(this, MainActivity.class));
            JSONObject result = new JSONObject();
            try { result.put("target", target); } catch (Exception ignored) { }
            result(call, result, null);
        }
    }
    @Override protected void onActivityResult(int code, int status, Intent data) {
        super.onActivityResult(code, status, data);
        if (code == 101 && pickerCall != null) {
            String id = pickerCall;
            pickerCall = null;
            if (status == RESULT_OK && data != null) stageClip(id, data.getClipData(), data.getData());
            else result(id, new JSONObject(), null);
        }
        if (code == 102 && saveCall != null) {
            String id = saveCall;
            saveCall = null;
            if (status == RESULT_OK && data != null && data.getData() != null) download(id, data.getData(), downloadPath, session);
            else result(id, new JSONObject(), null);
        }
    }
    private void beginRecording(String id) {
        try {
            if (recorder != null) throw new IOException("Já está gravando.");
            recorder = new PcmRecorder(new File(getCacheDir(), fileId() + ".wav"));
            result(id, new JSONObject(), null);
        } catch (Exception error) { result(id, null, error.getMessage()); }
    }
    private void launchMonitor(String id) {
        try {
            Intent intent = new Intent(this, MonitorService.class);
            MonitorService.session = session;
            startForegroundService(intent);
            result(id, new JSONObject().put("monitoring", true), null);
        } catch (Exception error) { result(id, null, error.getMessage()); }
    }
    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        boolean granted = grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED;
        if (code == 103 && microphoneCall != null) {
            if (granted) beginRecording(microphoneCall);
            else result(microphoneCall, null, "Permita o microfone para ditar.");
            microphoneCall = null;
        }
        if (code == 104 && monitorCall != null) {
            if (granted) launchMonitor(monitorCall);
            else result(monitorCall, null, "Permita notificações para acompanhar tarefas.");
            monitorCall = null;
        }
    }
    private void finishSpeech(String utterance, String error) {
        int separator = utterance.indexOf(':');
        if (separator < 0) return;
        runOnUiThread(() -> {
            String token = utterance.substring(0, separator);
            if (!token.equals(speechToken) || isDestroyed()) return;
            speechToken = null;
            if (error != null) speech.stop();
            web.evaluateJavascript("window.mobileSpeechEnded(" + JSONObject.quote(token) + ","
                    + (error == null ? "null" : JSONObject.quote(error)) + ")", null);
        });
    }
    private void readAloud(String id, String text, String token) {
        if (!token.equals(speechToken)) {
            result(id, new JSONObject(), null);
            return;
        }
        var voices = speechReady ? speech.getVoices() : null;
        var voice = voices != null ? voices.stream().filter(item -> !item.isNetworkConnectionRequired()
                && "pt".equals(item.getLocale().getLanguage()))
                .findFirst().orElseGet(() -> voices.stream()
                        .filter(item -> !item.isNetworkConnectionRequired()).findFirst().orElse(null)) : null;
        if (voice == null || speech.setVoice(voice) < 0) {
            speechToken = null;
            result(id, null, "Instale uma voz offline nas configurações do Android.");
            return;
        }
        speech.stop();
        int limit = android.speech.tts.TextToSpeech.getMaxSpeechInputLength();
        for (int start = 0; start < text.length(); ) {
            int end = Math.min(text.length(), start + limit);
            if (end < text.length() && Character.isHighSurrogate(text.charAt(end - 1))) end--;
            String utterance = token + ":" + (end == text.length() ? "final" : String.valueOf(start));
            if (speech.speak(text.substring(start, end), android.speech.tts.TextToSpeech.QUEUE_ADD, null, utterance) < 0) {
                speechToken = null;
                speech.stop();
                result(id, null, "O Android não conseguiu ler a mensagem.");
                return;
            }
            start = end;
        }
        result(id, new JSONObject(), null);
    }
    public class Bridge {
        @JavascriptInterface public void loadState(String id) {
            job(id, () -> {
                String saved = getPreferences(MODE_PRIVATE).getString("draft_state", "");
                return saved.isEmpty() ? new JSONObject() : new JSONObject(decrypt(saved));
            });
        }
        @JavascriptInterface public void saveState(String id, String value) {
            try {
                if (value.length() > 4_000_000) throw new IOException("Rascunhos excedem o espaço disponível.");
                getPreferences(MODE_PRIVATE).edit().putString("draft_state", encrypt(value)).apply();
                result(id, new JSONObject(), null);
            } catch (Exception error) { result(id, null, error.getMessage()); }
        }
        @JavascriptInterface public void pick(String id) {
            runOnUiThread(() -> {
                if (pickerCall != null) { result(id, null, "O seletor já está aberto."); return; }
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*")
                        .addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try { pickerCall = id; startActivityForResult(intent, 101); }
                catch (Exception error) { pickerCall = null; result(id, null, error.getMessage()); }
            });
        }
        @JavascriptInterface public void clipboard(String id) {
            runOnUiThread(() -> stageClip(id, getSystemService(ClipboardManager.class).getPrimaryClip(), null));
        }
        @JavascriptInterface public void copy(String id, String text) {
            runOnUiThread(() -> {
                getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("Verna", text));
                result(id, new JSONObject(), null);
            });
        }
        @JavascriptInterface public void incoming(String id) { runOnUiThread(() -> receiveIntent(id)); }
        @JavascriptInterface public void stageBase64(String id, String name, String encoded) {
            job(id, () -> {
                if (encoded.length() > 35 * 1024 * 1024) throw new IOException("O arquivo excede 25 MiB.");
                return stage(name, new ByteArrayInputStream(Base64.decode(encoded, Base64.DEFAULT)));
            });
        }
        @JavascriptInterface public void uploadFile(String id, int cid, String file, String name) {
            Session current = session;
            job(id, () -> upload(current, cid, file, name, false));
        }
        @JavascriptInterface public void discardFile(String id, String file) {
            job(id, () -> new JSONObject().put("deleted", staged(file).delete()));
        }
        @JavascriptInterface public void saveFile(String id, int cid, String file, String name) {
            runOnUiThread(() -> {
                if (saveCall != null) { result(id, null, "O seletor de destino já está aberto."); return; }
                if (!file.matches("[a-zA-Z0-9_-]{1,80}")) { result(id, null, "Arquivo inválido."); return; }
                Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/octet-stream")
                        .addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_TITLE, name);
                try {
                    saveCall = id;
                    downloadPath = "/v2/download?cid=" + cid + "&id=" + file;
                    startActivityForResult(intent, 102);
                } catch (Exception error) { saveCall = null; result(id, null, error.getMessage()); }
            });
        }
        @JavascriptInterface public void microphone(String id, boolean start, int cid) {
            runOnUiThread(() -> {
                if (start) {
                    if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) beginRecording(id);
                    else {
                        microphoneCall = id;
                        requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 103);
                    }
                    return;
                }
                PcmRecorder current = recorder;
                recorder = null;
                if (current == null) { result(id, null, "Nenhuma gravação aberta."); return; }
                Session connection = session;
                job(id, () -> {
                    File audio = current.finish();
                    String file = fileId();
                    File pending = staged(file);
                    try {
                        if (!audio.renameTo(pending)) throw new IOException("Falha ao preparar a gravação.");
                        upload(connection, cid, file, "Ditado.wav", true);
                        return connection.json("POST", "/v2/voice", new JSONObject()
                                .put("conversation_id", cid).put("id", file).toString());
                    } finally {
                        audio.delete();
                        pending.delete();
                    }
                });
            });
        }
        @JavascriptInterface public void speak(String id, String text, String token) {
            runOnUiThread(() -> {
                if (text.isEmpty()) {
                    speechToken = null;
                    if (speech != null) speech.stop();
                    result(id, new JSONObject(), null);
                    return;
                }
                if (speechReady) {
                    speechToken = token;
                    readAloud(id, text, token);
                } else if (speech == null) {
                    speechToken = token;
                    speech = new android.speech.tts.TextToSpeech(MainActivity.this, status -> {
                        speechReady = status == android.speech.tts.TextToSpeech.SUCCESS;
                        if (speechReady) speech.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                            @Override public void onStart(String utterance) { }
                            @Override public void onDone(String utterance) {
                                if (utterance.endsWith(":final")) finishSpeech(utterance, null);
                            }
                            @Override public void onError(String utterance) {
                                finishSpeech(utterance, "O Android interrompeu a leitura da mensagem.");
                            }
                        });
                        readAloud(id, text, token);
                    });
                } else result(id, null, "Aguarde a inicialização da voz Android.");
            });
        }
        @JavascriptInterface public void monitor(String id, String action) {
            runOnUiThread(() -> {
                if ("stop".equals(action)) stopService(new Intent(MainActivity.this, MonitorService.class));
                if ("start".equals(action)) {
                    if (android.os.Build.VERSION.SDK_INT >= 33 &&
                            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                        monitorCall = id;
                        requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 104);
                    } else launchMonitor(id);
                } else {
                    try { result(id, new JSONObject().put("monitoring", !"stop".equals(action) && MonitorService.running), null); }
                    catch (Exception ignored) { }
                }
            });
        }
        @JavascriptInterface public void config(String id) {
            try { result(id, new JSONObject().put("endpoint", session.endpoint()).put("paired", !session.token().isEmpty()), null); }
            catch (Exception ignored) { }
        }
        @JavascriptInterface public void pair(String id, String address, String secret) {
            job(id, () -> {
                URI uri = new URI(address.trim());
                if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null ||
                    uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null ||
                    !(uri.getPath().isEmpty() || "/".equals(uri.getPath()))) throw new IOException("Use um endereço como http://192.168.1.10:8765");
                String base = address.trim().replaceAll("/+$", ""), credential = secret.trim();
                if (!credential.matches("[A-Za-z0-9_-]{32,128}")) throw new IOException("Copie a chave exibida na Verna do PC.");
                Session previous = session;
                if (!previous.token().isEmpty() && !credential.equals(previous.token())) {
                    throw new IOException("Para trocar o endereço, informe a chave do pareamento atual.");
                }
                Session next = new Session(base, credential);
                JSONObject state = next.json("GET", "/v1/state", "");
                if (state.optInt("protocol") != 1) throw new IOException("Versão da Verna incompatível.");
                String saved = encrypt(new JSONObject().put("endpoint", base).put("token", credential).toString());
                getPreferences(MODE_PRIVATE).edit().putString("credentials", saved).apply();
                session = next;
                if (MonitorService.session == previous) MonitorService.session = next;
                return state;
            });
        }
        @JavascriptInterface public void request(String id, String method, String path, String body) {
            Session current = session;
            job(id, () -> {
                if (!("GET".equals(method) || "POST".equals(method))) throw new IOException("Método inválido.");
                return current.json(method, path, body);
            });
        }
        @JavascriptInterface public void forget(String id) {
            session = new Session("", "");
            stopService(new Intent(MainActivity.this, MonitorService.class));
            getPreferences(MODE_PRIVATE).edit().clear().apply();
            File[] staged = stagedFolder().listFiles();
            if (staged != null) for (File file : staged) file.delete();
            result(id, new JSONObject(), null);
        }
        @JavascriptInterface public void background() { runOnUiThread(() -> moveTaskToBack(true)); }
    }
    // Battery saver: the page drops animations and redraws streamed text less often.
    private void sendPowerSave() {
        if (web == null) return;
        boolean saving = getSystemService(android.os.PowerManager.class).isPowerSaveMode();
        web.evaluateJavascript("window.mobilePowerSave && window.mobilePowerSave(" + saving + ")", null);
    }
    private final android.content.BroadcastReceiver powerReceiver = new android.content.BroadcastReceiver() {
        @Override public void onReceive(android.content.Context context, Intent intent) { sendPowerSave(); }
    };
    @Override protected void onResume() {
        super.onResume();
        if (web != null) {
            web.resumeTimers();
            web.onResume();
            sendPowerSave();
            web.evaluateJavascript("window.mobileResume && window.mobileResume()", null);
        }
    }
    @Override protected void onPause() {
        if (recorder != null) recorder.stop();
        if (web != null) {
            web.evaluateJavascript("window.mobilePause && window.mobilePause()", null);
            web.onPause();
            // onPause alone keeps JavaScript timers running in the background.
            web.pauseTimers();
        }
        super.onPause();
    }
    // API 33+ uses the native dispatcher above. Legacy devices call this method.
    @android.annotation.SuppressLint("GestureBackNavigation")
    @Override public void onBackPressed() { web.evaluateJavascript("window.mobileBack()", null); }
    @Override protected void onDestroy() { try { unregisterReceiver(powerReceiver); } catch (IllegalArgumentException ignored) { } if (recorder != null) recorder.stop(); if (speech != null) speech.shutdown(); network.shutdownNow(); web.removeJavascriptInterface("VernaNative"); web.destroy(); super.onDestroy(); }
}
