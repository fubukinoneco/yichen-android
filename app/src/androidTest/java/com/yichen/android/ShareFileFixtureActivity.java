package com.yichen.android;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/** A separate test-APK UID owns the grants and dispatches the real OS Share intent. */
public final class ShareFileFixtureActivity extends Activity {
    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        String mode = getIntent().getStringExtra("fixture_mode");
        if (!Arrays.asList("grant_only", "send_single", "send_multiple", "send_duplicate", "send_invalid").contains(mode)) {
            throw new IllegalArgumentException("unknown synthetic share mode");
        }
        if ("grant_only".equals(mode)) {
            for (String name : ShareFileFixtureProvider.names) {
                grantUriPermission("com.yichen.android", ShareFileFixtureProvider.uri(name), Intent.FLAG_GRANT_READ_URI_PERMISSION);
            }
        } else {
            List<String> names;
            if ("send_multiple".equals(mode)) names = Arrays.asList("document.txt", "image.png");
            else if ("send_duplicate".equals(mode)) names = Arrays.asList("source.py", "source.py");
            else names = Collections.singletonList("source.py");
            ArrayList<Uri> files = new ArrayList<>();
            for (String name : names) files.add(ShareFileFixtureProvider.uri(name));
            boolean multiple = "send_multiple".equals(mode) || "send_duplicate".equals(mode);
            Intent share = new Intent(multiple ? Intent.ACTION_SEND_MULTIPLE : Intent.ACTION_SEND);
            share.setClassName("com.yichen.android", "com.yichen.android.MainActivity");
            share.setType("*/*");
            share.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_GRANT_READ_URI_PERMISSION);
            if (!"send_invalid".equals(mode)) {
                if (multiple) share.putParcelableArrayListExtra(Intent.EXTRA_STREAM, files);
                else share.putExtra(Intent.EXTRA_STREAM, files.get(0));
                ClipData clip = ClipData.newRawUri("SYNTHETIC SHARE", files.get(0));
                for (int index = 1; index < files.size(); index++) clip.addItem(new ClipData.Item(files.get(index)));
                share.setClipData(clip);
                share.putExtra(Intent.EXTRA_TEXT, "SYNTHETIC_SHARE_DRAFT_DO_NOT_SEND");
            }
            startActivity(share);
        }
        finish();
    }
}
