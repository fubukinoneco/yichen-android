package com.yichen.android;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

/** Test APK only; this separate process deliberately depends on Android/Java APIs alone. */
public final class ShareFileFixtureProvider extends ContentProvider {
    public static final String AUTHORITY = "com.yichen.synthetic.sharefiles";
    public static final List<String> names = Collections.unmodifiableList(
            Arrays.asList("large.mp4", "source.py", "document.txt", "image.png"));

    public static Uri uri(String name) {
        return Uri.parse("content://" + AUTHORITY + "/" + name);
    }

    private final AtomicInteger opens = new AtomicInteger();
    private final AtomicInteger writes = new AtomicInteger();
    private final Set<String> revoked = Collections.synchronizedSet(new HashSet<>());
    private File folder;

    private Context fixtureContext() {
        Context value = getContext();
        if (value == null) throw new IllegalStateException("synthetic fixture context unavailable");
        return value;
    }

    @Override public boolean onCreate() {
        folder = new File(fixtureContext().getFilesDir(), "synthetic-share-files");
        if (!folder.isDirectory() && !folder.mkdirs()) {
            throw new IllegalStateException("synthetic fixture directory unavailable");
        }
        try {
            try (RandomAccessFile large = new RandomAccessFile(new File(folder, "large.mp4"), "rw")) {
                large.setLength(512L * 1024 * 1024);
            }
            writeText("source.py", "# SYNTHETIC FILE\nprint('local-reference-only')\n");
            writeText("document.txt", "SYNTHETIC document attachment\n");
            Bitmap image = Bitmap.createBitmap(2, 2, Bitmap.Config.ARGB_8888);
            try (FileOutputStream output = new FileOutputStream(new File(folder, "image.png"))) {
                image.eraseColor(Color.GREEN);
                if (!image.compress(Bitmap.CompressFormat.PNG, 100, output)) {
                    throw new IllegalStateException("synthetic fixture PNG unavailable");
                }
            } finally {
                image.recycle();
            }
        } catch (IOException error) {
            throw new IllegalStateException("synthetic fixture creation failed", error);
        }
        return true;
    }

    private void writeText(String name, String text) throws IOException {
        try (FileOutputStream output = new FileOutputStream(new File(folder, name))) {
            output.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    private File file(Uri uri) {
        String name = uri.getLastPathSegment();
        if (!names.contains(name) || uri.getPathSegments().size() != 1) {
            throw new IllegalArgumentException("unknown synthetic file");
        }
        if (revoked.contains(name)) throw new SecurityException("synthetic revoked file");
        return new File(folder, name);
    }

    @Override public String getType(Uri uri) {
        switch (file(uri).getName()) {
            case "large.mp4": return "video/mp4";
            case "source.py": return "text/x-python";
            case "image.png": return "image/png";
            default: return "text/plain";
        }
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection,
            String[] selectionArgs, String sortOrder) {
        File source = file(uri);
        String[] columns = projection == null
                ? new String[] { OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE } : projection;
        MatrixCursor cursor = new MatrixCursor(columns);
        Object[] row = new Object[columns.length];
        for (int index = 0; index < columns.length; index++) {
            if (OpenableColumns.DISPLAY_NAME.equals(columns[index])) row[index] = source.getName();
            else if (OpenableColumns.SIZE.equals(columns[index])) row[index] = source.length();
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) {
            writes.incrementAndGet();
            throw new SecurityException("fixture is read-only");
        }
        opens.incrementAndGet();
        return ParcelFileDescriptor.open(file(uri), ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override public Bundle call(String method, String arg, Bundle extras) {
        Bundle result = new Bundle();
        switch (method) {
            case "stats":
                result.putInt("opens", opens.get());
                result.putInt("writes", writes.get());
                return result;
            case "revoke":
                if (!names.contains(arg)) throw new IllegalArgumentException("unknown synthetic file");
                revoked.add(arg);
                fixtureContext().revokeUriPermission(uri(arg), Intent.FLAG_GRANT_READ_URI_PERMISSION);
                return result;
            case "restore":
                if (!names.contains(arg)) throw new IllegalArgumentException("unknown synthetic file");
                revoked.remove(arg);
                return result;
            default: throw new IllegalArgumentException("unknown synthetic operation");
        }
    }

    @Override public Uri insert(Uri uri, ContentValues values) { throw new SecurityException("read-only"); }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new SecurityException("read-only");
    }
    @Override public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new SecurityException("read-only");
    }
}
