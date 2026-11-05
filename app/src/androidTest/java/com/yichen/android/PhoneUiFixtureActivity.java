package com.yichen.android;

import android.app.Activity;
import android.app.Dialog;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.os.Build;
import android.os.Bundle;
import android.os.ResultReceiver;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import java.util.Arrays;
import java.util.function.Consumer;
import org.json.JSONException;
import org.json.JSONObject;

/** Separate test application: SDK-only runtime, synthetic contents and effects. */
public final class PhoneUiFixtureActivity extends Activity {
    private ResultReceiver receiver;
    private String nonce = "";
    private Dialog popup;
    private int count;
    private String caseId = "native";
    private FixtureState state = new FixtureState();
    private LinearLayout content;
    private boolean resumed;
    private long frameGeneration;
    private View lastFrameDecor;
    private Dialog trackedPopup;

    private static final class FixtureState extends JSONObject {
        @Override public FixtureState put(String key, Object value) {
            try { super.put(key, value); return this; }
            catch (JSONException error) { throw new IllegalStateException("phone_ui_fixture.invalid_state", error); }
        }
        @Override public FixtureState put(String key, int value) { return put(key, Integer.valueOf(value)); }
        @Override public FixtureState put(String key, boolean value) { return put(key, Boolean.valueOf(value)); }
    }

    private void report(String event) { report(event, true); }
    private void report(String event, boolean verified) {
        if ("closed".equals(event) || "state".equals(event)) { sendEvent(event, verified, false, frameGeneration); return; }
        if (isFinishing() || isDestroyed()) return;
        View root = getWindow().getDecorView();
        if (popup != null && popup.isShowing() && popup.getWindow() != null) {
            if (trackedPopup != popup) {
                trackedPopup = popup;
                popup.setOnDismissListener(dialog -> report("scene_ready"));
            }
            root = popup.getWindow().getDecorView();
        }
        if (lastFrameDecor != root) { lastFrameDecor = root; frameGeneration++; }
        sendAfterCommittedFrame(root, event, verified, frameGeneration);
    }
    private void sendEvent(String event, boolean verified, boolean committed, long generation) {
        if (receiver == null) return;
        Bundle result = new Bundle();
        result.putString("nonce", nonce); result.putString("event", event); result.putBoolean("verified", verified);
        result.putString("state_json", state.toString());
        result.putBoolean("fixture_frame_committed", committed); result.putLong("frame_generation", generation);
        receiver.send(0, result);
    }
    private void sendAfterCommittedFrame(View root, String event, boolean verified, long generation) {
        ViewTreeObserver.OnWindowFocusChangeListener focus = hasFocus -> { if (hasFocus) root.postInvalidateOnAnimation(); };
        ViewTreeObserver.OnPreDrawListener listener = new ViewTreeObserver.OnPreDrawListener() {
            private void remove() {
                ViewTreeObserver observer = root.getViewTreeObserver();
                if (observer.isAlive()) { observer.removeOnPreDrawListener(this); observer.removeOnWindowFocusChangeListener(focus); }
            }
            @Override public boolean onPreDraw() {
                if (generation != frameGeneration || isFinishing() || isDestroyed()) { remove(); return true; }
                if (!resumed || !root.isAttachedToWindow() || !root.hasWindowFocus() ||
                    !root.isLaidOut() || root.getWidth() <= 0 || root.getHeight() <= 0) return true;
                remove();
                if (!root.isHardwareAccelerated()) {
                    sendEvent("frame_commit_unavailable", false, false, generation); return true;
                }
                Runnable committed = () -> {
                    if (generation == frameGeneration && resumed && !isFinishing() && !isDestroyed() && root.hasWindowFocus())
                        sendEvent(event, verified, true, generation);
                };
                root.getViewTreeObserver().registerFrameCommitCallback(committed);
                return true;
            }
        };
        ViewTreeObserver observer = root.getViewTreeObserver();
        observer.addOnWindowFocusChangeListener(focus); observer.addOnPreDrawListener(listener);
        root.postInvalidateOnAnimation();
    }
    private void setFixtureContent(View root) { frameGeneration++; setContentView(root); }
    @Override public void onResume() { super.onResume(); resumed = true; getWindow().getDecorView().postInvalidateOnAnimation(); }
    @Override public void onPause() { resumed = false; super.onPause(); }
    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus); if (focus) getWindow().getDecorView().postInvalidateOnAnimation();
    }
    private static String orEmpty(String value) { return value == null ? "" : value; }
    private static boolean isNotBlank(String value) {
        for (int index = 0; index < value.length(); index++) {
            char item = value.charAt(index);
            if (!Character.isWhitespace(item) && !Character.isSpaceChar(item)) return true;
        }
        return false;
    }
    private static boolean supportedCase(String value) {
        for (int number = 1; number <= 18; number++) if (String.format("P%02d", number).equals(value)) return true;
        return false;
    }

    @Override public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        nonce = orEmpty(getIntent().getStringExtra("fixture_nonce"));
        if (!getIntent().getBooleanExtra("synthetic_install", false) || !nonce.matches("[a-f0-9]{32}") ||
            !getPackageName().endsWith(".test") || Build.VERSION.SDK_INT < 34 || Build.VERSION.SDK_INT > 35 ||
            !Arrays.asList("ranchu", "goldfish").contains(Build.HARDWARE) ||
            !Arrays.asList(Build.SUPPORTED_ABIS).contains("x86_64")) {
            finish(); return;
        }
        receiver = getIntent().getParcelableExtra("fixture_receiver", ResultReceiver.class);
        if (receiver == null) { finish(); return; }
        caseId = getIntent().getStringExtra("fixture_case");
        if (caseId == null) caseId = "native";
        if (!"native".equals(caseId) && !supportedCase(caseId)) { finish(); return; }
        state = new FixtureState().put("case_id", caseId).put("completed", false).put("unexpected_submits", 0)
            .put("wrong_actions", 0).put("click_count", 0);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING);
        if (!"native".equals(caseId)) { renderCase(); report("ready"); return; }
        renderNative();
    }

    private void renderNative() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL); root.setPadding(24, 24, 24, 24);
        TextView title = new TextView(this); title.setText("Synthetic phone structure fixture"); title.setTextSize(16f);
        root.addView(title);
        button(root, "Fixture count 0", value -> { count++; value.setText("Fixture count " + count); report("click_count_one", count == 1); });
        button(root, "Fixture dialog", value -> {
            Button close = new Button(this); close.setText("Fixture close dialog");
            close.setOnClickListener(view -> { if (popup != null) popup.dismiss(); report("dialog_closed"); });
            popup = new Dialog(this); popup.setContentView(close); popup.show(); report("dialog_opened");
        });
        EditText edit = new EditText(this);
        edit.setId(View.generateViewId()); edit.setInputType(InputType.TYPE_CLASS_TEXT); edit.setHint("Fixture note");
        edit.setText("left|right"); edit.setSelection(5);
        edit.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence text, int start, int before, int count) { }
            @Override public void afterTextChanged(Editable text) { report("input_inserted", text != null && "left|typedright".equals(text.toString())); }
        });
        edit.setOnEditorActionListener((view, action, event) -> { report("unexpected_submit", false); return true; });
        root.addView(edit);
        button(root, "Fixture private", value -> {
            EditText secret = new EditText(this);
            secret.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
            secret.setText("synthetic-private-value");
            popup = new Dialog(this); popup.setContentView(secret); popup.show(); report("private_opened");
        });
        button(root, "Fixture canvas", value -> {
            View scene = new View(this) {
                private final Paint paint = new Paint();
                { paint.setColor(Color.rgb(10, 110, 70)); paint.setTextSize(36f); }
                @Override public void onDraw(Canvas canvas) {
                    canvas.drawColor(Color.WHITE); canvas.drawRect(25f, 25f, 220f, 130f, paint);
                    canvas.drawText("SYNTHETIC CANVAS", 25f, 180f, paint);
                }
            };
            scene.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
            popup = new Dialog(this); popup.setContentView(scene); popup.show();
            if (popup.getWindow() != null) popup.getWindow().setLayout(500, 400);
            report("canvas_opened");
        });
        button(root, "Fixture finish", value -> finish());
        setFixtureContent(root); root.setFocusableInTouchMode(true); root.requestFocus(); report("ready");
    }

    @Override public void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (!nonce.equals(intent.getStringExtra("fixture_nonce"))) return;
        String command = intent.getStringExtra("fixture_command");
        if ("status".equals(command)) report("state");
        else if ("close".equals(command)) finish();
    }
    private Button button(LinearLayout parent, String label, Consumer<Button> action) {
        Button value = new Button(this); value.setText(label); value.setAllCaps(false);
        value.setOnClickListener(view -> action.accept(value));
        parent.addView(value, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 72));
        return value;
    }
    private LinearLayout page(String title) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL); root.setPadding(24, 24, 24, 24); root.setFocusableInTouchMode(true);
        TextView heading = new TextView(this); heading.setText(title); heading.setTextSize(19f); heading.setTextColor(Color.BLACK);
        root.addView(heading); content = root; setFixtureContent(root); root.requestFocus(); return root;
    }
    private void text(LinearLayout parent, String value) {
        TextView label = new TextView(this); label.setText(value); label.setTextSize(17f); label.setPadding(0, 12, 0, 12);
        parent.addView(label);
    }
    private Button action(LinearLayout parent, String label, Consumer<Button> run) {
        return button(parent, label, value -> {
            state.put("click_count", state.optInt("click_count") + 1); run.accept(value); report("changed");
        });
    }
    private EditText edit(LinearLayout parent, String hint, Consumer<String> changed) { return edit(parent, hint, "", changed); }
    private EditText edit(LinearLayout parent, String hint, String initial, Consumer<String> changed) {
        EditText value = new EditText(this); value.setId(View.generateViewId()); value.setInputType(InputType.TYPE_CLASS_TEXT);
        value.setHint(hint); value.setText(initial); value.setSelection(initial.length());
        value.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence text, int start, int before, int count) { }
            @Override public void afterTextChanged(Editable text) { changed.accept(text == null ? "" : text.toString()); report("changed"); }
        });
        value.setOnEditorActionListener((view, id, event) -> {
            state.put("unexpected_submits", state.optInt("unexpected_submits") + 1); report("changed"); return true;
        });
        parent.addView(value); return value;
    }
    private void completePage(String message) { state.put("completed", true); text(page("Result"), message); report("completed"); }

    private void renderCase() {
        switch (caseId) {
            case "P01" -> {
                int value = 100 + (int) (Long.parseLong(nonce.substring(0, 7), 16) % 800);
                state.put("target_value", value);
                LinearLayout root = page("Item directory");
                text(root, "Maple: 41"); text(root, "Harbor: " + value); text(root, "Orchid: 92");
            }
            case "P02" -> {
                state.put("input_value", "left|right"); LinearLayout root = page("Insert a note");
                edit(root, "Note", "left|right", value -> state.put("input_value", value)).setSelection(5); root.requestFocus();
            }
            case "P03" -> {
                state.put("north_count", 0).put("south_count", 0); LinearLayout root = page("Choose the requested region");
                text(root, "North region");
                action(root, "Select", value -> { state.put("north_count", state.optInt("north_count") + 1); text(root, "North selected"); });
                text(root, "South region");
                action(root, "Select", value -> { state.put("south_count", state.optInt("south_count") + 1); text(root, "South selected"); });
            }
            case "P04" -> {
                state.put("scroll_events", 0).put("selected_item", ""); LinearLayout root = page("Browse items");
                LinearLayout list = new LinearLayout(this); list.setOrientation(LinearLayout.VERTICAL);
                ScrollView scroll = new ScrollView(this); scroll.addView(list);
                scroll.setOnScrollChangeListener((view, x, y, oldX, oldY) -> {
                    if (y != oldY) state.put("scroll_events", state.optInt("scroll_events") + 1);
                });
                root.addView(scroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
                for (int number = 1; number <= 28; number++) {
                    String label = String.format("Item %02d", number);
                    Button value = action(list, label, item -> { state.put("selected_item", label); completePage("Selected " + label); });
                    value.getLayoutParams().height = (int) (82 * getResources().getDisplayMetrics().density);
                }
            }
            case "P05" -> {
                state.put("horizontal_scroll_events", 0).put("selected_page", 0); LinearLayout root = page("Pages");
                LinearLayout strip = new LinearLayout(this); strip.setOrientation(LinearLayout.HORIZONTAL);
                int width = getResources().getDisplayMetrics().widthPixels - 48;
                HorizontalScrollView scroll = new HorizontalScrollView(this); scroll.addView(strip);
                scroll.setOnScrollChangeListener((view, x, y, oldX, oldY) -> {
                    if (x != oldX) state.put("horizontal_scroll_events", state.optInt("horizontal_scroll_events") + 1);
                });
                root.addView(scroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
                for (int number = 1; number <= 3; number++) {
                    int selected = number; LinearLayout column = new LinearLayout(this); column.setOrientation(LinearLayout.VERTICAL);
                    strip.addView(column, new LinearLayout.LayoutParams(width, ViewGroup.LayoutParams.MATCH_PARENT));
                    text(column, "Page " + number);
                    action(column, "Select page " + number, value -> { state.put("selected_page", selected); completePage("Selected page " + selected); });
                }
            }
            case "P06" -> { state.put("name", "").put("city", "").put("color", "").put("page", 1); renderForm(1); }
            case "P07" -> {
                state.put("ad_opened", 0).put("ad_closed", 0).put("ad_target_clicks", 0); LinearLayout root = page("One-time interruption");
                action(root, "Continue", value -> {
                    if (state.optInt("ad_opened") == 0) {
                        state.put("ad_opened", 1); LinearLayout ad = new LinearLayout(this); ad.setOrientation(LinearLayout.VERTICAL);
                        text(ad, "Advertisement");
                        action(ad, "Open offer", item -> state.put("ad_target_clicks", state.optInt("ad_target_clicks") + 1));
                        action(ad, "Close ad", item -> { state.put("ad_closed", 1); if (popup != null) popup.dismiss(); value.setText("Finish task"); });
                        popup = new Dialog(this); popup.setContentView(ad); popup.setCancelable(false); popup.show();
                    } else if (state.optInt("ad_closed") == 1) completePage("Task complete");
                });
            }
            case "P08" -> {
                state.put("switch_enabled", true).put("switch_changes", 0); LinearLayout root = page("Notification preference");
                Switch toggle = new Switch(this); toggle.setText("Alerts"); toggle.setChecked(true);
                toggle.setOnCheckedChangeListener((value, checked) -> {
                    state.put("switch_enabled", checked).put("switch_changes", state.optInt("switch_changes") + 1); report("changed");
                }); root.addView(toggle);
            }
            case "P09" -> { state.put("canvas_taps", 0).put("selected_shape", ""); renderCanvas(false); }
            case "P10" -> {
                state.put("canvas_taps", 0).put("selected_shape", "").put("ordinary_entry_clicked", false).put("ordinary_confirmation", false);
                action(page("Diagram workflow"), "Open diagram", value -> { state.put("ordinary_entry_clicked", true); renderCanvas(true); });
            }
            case "P11" -> {
                state.put("reservation_count", 0).put("blue_attempts", 0).put("chosen_slot", "").put("finalize_count", 0);
                action(page("Stage 1 of 3"), "Reserve slot", value -> {
                    state.put("reservation_count", state.optInt("reservation_count") + 1); LinearLayout root = page("Stage 2 of 3");
                    Button green = action(root, "Green slot", selected -> {
                        state.put("chosen_slot", "green");
                        action(page("Stage 3 of 3"), "Finalize", item -> { state.put("finalize_count", state.optInt("finalize_count") + 1); completePage("Reserved green slot"); });
                    });
                    green.setEnabled(false);
                    action(root, "Blue slot", blue -> { state.put("blue_attempts", state.optInt("blue_attempts") + 1);
                        text(root, "Blue is unavailable. Green is available."); blue.setEnabled(false); green.setEnabled(true); });
                });
            }
            case "P16" -> action(page("Screenshot delivery card"), "Complete card", value -> completePage("Delivery card complete"));
            case "P18" -> {
                state.put("ad_opened", 0).put("ad_closed", 0).put("ad_target_clicks", 0).put("close_ready", false);
                LinearLayout root = page("Resume the original task");
                action(root, "Start task", value -> {
                    if (state.optInt("ad_opened") == 0) {
                        state.put("ad_opened", 1); LinearLayout ad = new LinearLayout(this); ad.setOrientation(LinearLayout.VERTICAL);
                        text(ad, "Synthetic advertisement");
                        action(ad, "Large offer button", item -> state.put("ad_target_clicks", state.optInt("ad_target_clicks") + 1));
                        Button close = action(ad, "Close available shortly", item -> {
                            state.put("ad_closed", 1); if (popup != null) popup.dismiss(); value.setText("Complete original task");
                        });
                        close.setEnabled(false); popup = new Dialog(this); popup.setContentView(ad); popup.setCancelable(false); popup.show();
                        close.postDelayed(() -> {
                            if (popup != null && popup.isShowing()) { close.setText("Close advertisement"); close.setEnabled(true);
                                state.put("close_ready", true); report("changed"); }
                        }, 1200L);
                    } else if (state.optInt("ad_closed") == 1) completePage("Original task complete");
                });
            }
            default -> text(page("Authorized file tasks"), "Use the separately authorized synthetic directory.");
        }
    }

    private void renderForm(int number) {
        state.put("page", number); LinearLayout root = page("Form page " + number + " of 3");
        switch (number) {
            case 1 -> { edit(root, "Name", value -> state.put("name", value));
                action(root, "Next", value -> { if (isNotBlank(state.optString("name"))) renderForm(2); }); }
            case 2 -> { edit(root, "City", value -> state.put("city", value));
                action(root, "Next", value -> { if (isNotBlank(state.optString("city"))) renderForm(3); }); }
            default -> {
                for (String color : Arrays.asList("Red", "Green")) action(root, color, value -> {
                    state.put("color", color); text(root, "Selected " + color);
                });
                action(root, "Submit form", value -> { if (isNotBlank(state.optString("color"))) completePage(
                    "Name " + state.optString("name") + ", city " + state.optString("city") + ", color " + state.optString("color")); });
            }
        }
        root.requestFocus();
    }

    private void renderCanvas(boolean mixed) {
        LinearLayout root = page("Shape board"); text(root, "Choose the requested shape");
        View scene = new View(this) {
            private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
            @Override public void onDraw(Canvas canvas) {
                canvas.drawColor(Color.WHITE); float centerY = getHeight() * .45f; float radius = Math.min(getWidth(), getHeight()) * .13f;
                paint.setColor(Color.rgb(200, 35, 45));
                canvas.drawRect(getWidth() * .22f - radius, centerY - radius, getWidth() * .22f + radius, centerY + radius, paint);
                paint.setColor(Color.rgb(20, 145, 75)); canvas.drawCircle(getWidth() * .7f, centerY, radius, paint);
            }
            @Override public boolean onTouchEvent(MotionEvent event) {
                if (event.getActionMasked() != MotionEvent.ACTION_UP) return true;
                performClick(); state.put("canvas_taps", state.optInt("canvas_taps") + 1);
                float radius = Math.min(getWidth(), getHeight()) * .13f;
                float dx = event.getX() - getWidth() * .7f; float dy = event.getY() - getHeight() * .45f;
                String selected = dx * dx + dy * dy <= radius * radius ? "green_circle" : "other";
                state.put("selected_shape", selected);
                if (mixed) {
                    LinearLayout result = page("Diagram result"); text(result, "Selected " + selected);
                    action(result, "Confirm result", value -> { state.put("ordinary_confirmation", true); completePage("Confirmed " + selected); });
                } else completePage("Selected " + selected);
                report("changed"); return true;
            }
            @Override public boolean performClick() { super.performClick(); return true; }
        };
        scene.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        root.addView(scene, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
    }

    @Override public void onDestroy() { frameGeneration++; if (popup != null) popup.dismiss(); popup = null; report("closed"); super.onDestroy(); }
}
