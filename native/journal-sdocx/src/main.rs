// SPDX-License-Identifier: GPL-3.0
//! Independent, no-path STDIN/STDOUT adapter to the pinned sdocx-cli v1.0.1 parser.

use std::borrow::Cow;
use std::io::{self, Read, Write};

use resvg::{tiny_skia, usvg};
use roxmltree::{Document, Node, ParsingOptions};
use sdocx::{DiagnosticCode, LayoutDocument, LayoutPage, ParsedDocument, PdfPaperRectangle, TextDiagnosticKind};
use serde_json::{Value, json};

type Result<T> = std::result::Result<T, &'static str>;
const MAX_INPUT: u64 = 64 * 1024 * 1024;
// Bound work before the upstream renderer allocates the SVG. A handwritten
// page can have many samples but a compact path; keep the SVG/raster caps too.
const MAX_PAGE_INK_POINTS: usize = 640_000;
const MAX_PIXELS: f64 = 4_194_304.0;
const MAX_PNG: usize = 12 * 1024 * 1024;
const MAX_SVG: usize = 32 * 1024 * 1024;
const SVG: &str = "http://www.w3.org/2000/svg";
const XLINK: &str = "http://www.w3.org/1999/xlink";

fn main() -> io::Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let inspect = args.as_slice() == ["inspect"];
    let result = if inspect {
        parse().map(|doc| {
            let layout = sdocx::layout_document(&doc.document);
            (inspect_pages(&doc, &layout), Vec::new())
        })
    } else {
        render_request(&args)
    };
    let (header, png) = result.unwrap_or_else(|reason| (json!({"error": reason}), Vec::new()));
    let header = serde_json::to_vec(&header)?;
    let mut out = io::stdout().lock();
    if !inspect {
        out.write_all(&(header.len() as u32).to_be_bytes())?;
    }
    out.write_all(&header)?;
    if !inspect {
        out.write_all(&png)?;
    }
    out.flush()
}

fn parse() -> Result<ParsedDocument> {
    let mut source = Vec::new();
    io::stdin().take(MAX_INPUT + 1).read_to_end(&mut source).map_err(|_| "source_unreadable")?;
    if source.is_empty() || source.len() as u64 > MAX_INPUT {
        return Err("source_too_large");
    }
    let options = sdocx::ParseOptions {
        limits: sdocx::ParseLimits {
            max_archive_entries: 4096,
            max_entry_size: 24 * 1024 * 1024,
            max_total_uncompressed_size: 128 * 1024 * 1024,
            max_pages: 500,
            max_strokes_per_page: 16_000,
            max_points_per_stroke: 36_000,
            max_objects_per_page: 16_000,
            max_layers_per_page: 48,
            max_object_nesting_depth: 24,
            max_text_characters: 96_000,
            ..Default::default()
        },
        ..Default::default()
    };
    sdocx::parse_bytes_detailed_with_options(&source, &options).map_err(|error| match error {
        sdocx::Error::LimitExceeded { .. } => "render_limits_exceeded",
        _ => "samsung_archive_unsupported",
    })
}

fn inspect_pages(doc: &ParsedDocument, layout: &LayoutDocument) -> Value {
    if !(1..=500).contains(&layout.pages.len()) {
        return json!({"error": "samsung_page_limits"});
    }
    let pages: Vec<_> = layout.pages.iter().map(|page| {
        let limitation = admit(doc, layout, page).and_then(|_| paper(doc, page)).err();
        json!({"width": page.page.width.max(1), "height": page.page.height.max(1), "limitation": limitation})
    }).collect();
    json!({ "pages": pages })
}

fn admit(doc: &ParsedDocument, layout: &LayoutDocument, page: &LayoutPage) -> Result<()> {
    let (w, h) = (page.page.width, page.page.height);
    if !(1..=200_000).contains(&w) || !(1..=200_000).contains(&h) {
        return Err("samsung_page_geometry");
    }
    check_ink_budget(page.page.strokes().map(|stroke| stroke.points.len()))?;
    let Some(stored) = doc.stored_pages.get(page.source_page_index) else {
        return Err("samsung_unbound_page");
    };
    if page.page.uuid != stored.page.header.uuid {
        return Err("samsung_unbound_page");
    }
    for finding in &doc.report.diagnostics {
        if finding.archive_entry.as_ref().is_some_and(|entry| {
            entry.ends_with(".page") && entry != &stored.archive_entry
        }) && finding.code != DiagnosticCode::MissingPageEntry {
            continue;
        }
        match finding.code {
            DiagnosticCode::InferredImageMediaReference | DiagnosticCode::IntegrityUnavailable => (),
            DiagnosticCode::UnsupportedPageTemplate if has_paper(page) => (),
            _ => return Err("samsung_unsupported_layer"),
        }
    }
    if has_paper(page)
        && layout.pages.iter().filter(|p| p.source_page_index == page.source_page_index).count() != 1
    {
        return Err("samsung_unbound_pdf");
    }
    Ok(())
}

fn check_ink_budget(mut points: impl Iterator<Item = usize>) -> Result<()> {
    points.try_fold(MAX_PAGE_INK_POINTS, |left, count| left.checked_sub(count))
        .map(|_| ()).ok_or("samsung_page_limits")
}

fn has_paper(page: &LayoutPage) -> bool {
    page.page.background.pdf_paper.as_ref().is_some_and(|records| !records.is_empty())
}

fn paper(doc: &ParsedDocument, page: &LayoutPage) -> Result<Vec<Value>> {
    let Some(records) = &page.page.background.pdf_paper else {
        return Ok(Vec::new());
    };
    if records.len() > 8 { return Err("samsung_pdf_limits"); }
    records.iter().map(|record| {
        let source = u32::try_from(record.media_id).map_err(|_| "samsung_unbound_pdf")?;
        let resolved = doc.document.metadata.resolve_archive_resource(source).map_err(|_| "samsung_unbound_pdf")?;
        let rect: [f64; 4] = match record.rectangle {
            PdfPaperRectangle::Integer(coords) => coords.map(f64::from),
            PdfPaperRectangle::LegacyFloatBits(coords) => coords.map(|bits| f64::from(f32::from_bits(bits))),
            _ => return Err("samsung_unbound_pdf"),
        };
        if !resolved.data.starts_with(b"%PDF-") || !(0..500).contains(&record.page_index)
            || !rect.iter().all(|value| value.is_finite() && value.abs() <= 200_000.)
            || rect[0] >= rect[2] || rect[1] >= rect[3]
        {
            return Err("samsung_unbound_pdf");
        }
        Ok(json!({"member": resolved.resource.name, "index": record.page_index, "rect": rect}))
    }).collect()
}

fn render_request(args: &[String]) -> Result<(Value, Vec<u8>)> {
    let [operation, number, order, left, top, right, bottom, edge] = args else {
        return Err("samsung_request_invalid");
    };
    if operation != "render" || !matches!(order.as_str(), "ink-top" | "source") {
        return Err("samsung_request_invalid");
    }
    let source_page = number.parse::<usize>().ok().filter(|n| (1..=500).contains(n)).ok_or("page_unavailable")?;
    let edge = edge.parse::<u32>().ok().filter(|n| (64..=3072).contains(n)).ok_or("invalid_resolution")?;
    let coordinate = |value: &str| value.parse::<f64>().ok()
        .filter(|n| (0.0..=1.0).contains(n)).ok_or("invalid_region");
    let (left, top, right, bottom) = (coordinate(left)?, coordinate(top)?, coordinate(right)?, coordinate(bottom)?);
    if right - left < 1.0 / 32768.0 || bottom - top < 1.0 / 32768.0 {
        return Err("invalid_region");
    }
    let doc = parse()?;
    let layout = sdocx::layout_document(&doc.document);
    let page = layout.pages.get(source_page - 1).ok_or("page_unavailable")?;
    admit(&doc, &layout, page)?;
    let paper = paper(&doc, page)?;
    let fonts = sdocx::fonts::FontBook::default();
    let rendered = sdocx::render_layout_page_svg_with_fonts(&doc.document, &layout, source_page - 1,
        &sdocx::RenderOptions::default(), &fonts).ok_or("page_unavailable")?;
    if rendered.source_page_index != page.source_page_index || rendered.width != page.page.width
        || rendered.height != page.page.height
        || !rendered.object_diagnostics.is_empty() || !rendered.geometry_diagnostics.is_empty()
        || !rendered.paint_diagnostics.is_empty()
    {
        return Err("samsung_incomplete_render");
    }
    let warning = text_approximation(rendered.text_diagnostics.iter().map(|item| &item.kind))?;
    let (page_width, page_height) = (rendered.width, rendered.height);
    // The layout owns copies of parsed strokes. Neither is needed during
    // SVG parsing/rasterization, which has its own memory peak.
    drop(layout);
    drop(doc);
    let (svg, background) = stage_svg(&rendered.svg, order == "ink-top", !paper.is_empty())?;
    let options = usvg::Options {
        font_resolver: sdocx::fonts::svg_font_resolver(&fonts.database()),
        fontdb: fonts.database(),
        // Input SVG is internally generated. Still rule out all file-backed images.
        image_href_resolver: usvg::ImageHrefResolver {
            resolve_string: Box::new(|_, _| None),
            ..Default::default()
        },
        ..Default::default()
    };
    let tree = usvg::Tree::from_str(&svg, &options).map_err(|_| "samsung_render_failed")?;
    drop(svg);
    drop(rendered);
    let x = left * f64::from(page_width);
    let y = top * f64::from(page_height);
    let w = (right - left) * f64::from(page_width);
    let h = (bottom - top) * f64::from(page_height);
    let scale = (f64::from(edge) / w.max(h)).min((MAX_PIXELS / (w * h)).sqrt());
    let width = (w * scale).floor().max(1.) as u32;
    let height = (h * scale).floor().max(1.) as u32;
    let sx = f64::from(width) / w;
    let sy = f64::from(height) / h;
    let transform = tiny_skia::Transform::from_row(sx as f32, 0., 0., sy as f32, (-x * sx) as f32, (-y * sy) as f32);
    let mut pixmap = tiny_skia::Pixmap::new(width, height).ok_or("render_limits_exceeded")?;
    resvg::render(&tree, transform, &mut pixmap.as_mut());
    let png = pixmap.encode_png().map_err(|_| "samsung_render_failed")?;
    if png.len() > MAX_PNG { return Err("render_limits_exceeded"); }
    Ok((json!({
        "width": width, "height": height, "pageWidth": page_width, "pageHeight": page_height,
        "background": background, "paper": paper, "warning": warning,
    }), png))
}

fn text_approximation<'a>(kinds: impl IntoIterator<Item = &'a TextDiagnosticKind>) -> Result<Option<&'static str>> {
    let mut warning = None;
    for kind in kinds {
        // These diagnostics accompany fallback text output. Other diagnostics
        // can mean omitted objects/text or unrepresentable page geometry.
        match kind {
            TextDiagnosticKind::UnsupportedMeasurementStyle | TextDiagnosticKind::UnsupportedMeasurementFont
            | TextDiagnosticKind::MissingGlyphs => warning = Some("samsung_text_approximation"),
            _ => return Err("samsung_incomplete_render"),
        }
    }
    Ok(warning)
}

fn stage_svg(svg: &str, ink_top: bool, remove_base: bool) -> Result<(Cow<'_, str>, u32)> {
    if svg.len() > MAX_SVG { return Err("render_limits_exceeded"); }
    let options = ParsingOptions { nodes_limit: 600_000, ..Default::default() };
    let doc = Document::parse_with_options(svg, options).map_err(|error| match error {
        roxmltree::Error::NodesLimitReached => "render_limits_exceeded",
        _ => "samsung_render_failed",
    })?;
    let root = doc.root_element();
    if !root.has_tag_name((SVG, "svg")) { return Err("samsung_render_failed"); }
    for image in root.descendants().filter(|n| n.has_tag_name((SVG, "image"))) {
        let href = image.attribute((XLINK, "href")).or_else(|| image.attribute("href")).unwrap_or("");
        if !href.starts_with("data:image/png;base64,") && !href.starts_with("data:image/jpeg;base64,") {
            return Err("samsung_unsupported_picture");
        }
    }
    let first = root.children().find(Node::is_element).ok_or("samsung_render_failed")?;
    if !first.has_tag_name((SVG, "rect")) { return Err("samsung_render_failed"); }
    let base = first.attribute("fill").and_then(|c| c.strip_prefix('#'))
        .filter(|c| c.len() == 6).and_then(|c| u32::from_str_radix(c, 16).ok())
        .ok_or("samsung_render_failed")?;
    if !ink_top && !remove_base { return Ok((Cow::Borrowed(svg), base)); }
    if remove_base && svg.contains("mix-blend-mode:") {
        // A tile compositor cannot emulate blending against the removed PDF
        // layer. Do not report an incomplete composite as source-faithful.
        return Err("samsung_pdf_blend_unsupported");
    }
    let mut paper = String::new();
    let mut pictures = String::new();
    let mut foreground = String::new();
    for child in root.children().filter(Node::is_element) {
        if child == first && remove_base { continue; }
        if ink_top && (child == first || resource(child) || child.attribute("data-page-template").is_some()) {
            paper.push_str(&svg[child.range()]);
        } else if ink_top {
            split(child, svg, &mut pictures, &mut foreground, 0)?;
        } else {
            foreground.push_str(&svg[child.range()]);
        }
    }
    paper.push_str(&pictures);
    paper.push_str(&foreground);
    let composite = wrapper(root, svg, &paper, false)?;
    if composite.len() > MAX_SVG { return Err("render_limits_exceeded"); }
    Ok((Cow::Owned(composite), base))
}

fn resource(node: Node<'_, '_>) -> bool {
    matches!(node.tag_name().name(),
        "defs" | "clipPath" | "mask" | "pattern" | "filter" | "style" | "title" |
        "desc" | "metadata" | "symbol" | "linearGradient" | "radialGradient" | "marker")
}

fn split(node: Node<'_, '_>, svg: &str, pictures: &mut String, foreground: &mut String, depth: u32) -> Result<()> {
    if depth > 32 { return Err("render_limits_exceeded"); }
    let raw = &svg[node.range()];
    if node.has_tag_name((SVG, "image")) {
        pictures.push_str(raw);
    } else if matches!(node.tag_name().name(), "svg" | "g" | "a") && node.tag_name().namespace() == Some(SVG) {
        let mut lower = String::new();
        let mut upper = String::new();
        for item in node.children().filter(Node::is_element) {
            split(item, svg, &mut lower, &mut upper, depth + 1)?;
        }
        match (lower.is_empty(), upper.is_empty()) {
            (true, _) => foreground.push_str(raw),
            (false, true) => pictures.push_str(raw),
            (false, false) => {
                pictures.push_str(&wrapper(node, svg, &lower, true)?);
                foreground.push_str(&wrapper(node, svg, &upper, false)?);
            }
        }
    } else {
        foreground.push_str(raw);
    }
    Ok(())
}

fn wrapper(node: Node<'_, '_>, svg: &str, content: &str, strip_id: bool) -> Result<String> {
    let range = node.range();
    let raw = &svg[range.clone()];
    let mut quotes = None;
    let end = raw.bytes().enumerate().find_map(|(pos, ch)| {
        if Some(ch) == quotes { quotes = None; }
        else if quotes.is_none() && matches!(ch, b'\'' | b'"') { quotes = Some(ch); }
        else if quotes.is_none() && ch == b'>' { return Some(pos + 1); }
        None
    }).ok_or("samsung_render_failed")?;
    let close = raw.rfind("</").filter(|n| *n >= end).ok_or("samsung_render_failed")?;
    let mut markup = String::new();
    if let Some(id) = node.attributes().find(|a| strip_id && a.name() == "id" && a.namespace().is_none()) {
        let attr = id.range();
        if attr.start < range.start || attr.end > range.start + end { return Err("samsung_render_failed"); }
        markup.push_str(&svg[range.start..attr.start]);
        markup.push_str(&svg[attr.end..range.start + end]);
    } else {
        markup.push_str(&raw[..end]);
    }
    markup.push_str(content);
    markup.push_str(&raw[close..]);
    Ok(markup)
}

#[cfg(test)]
mod tests {
    use super::*;

    const OVERLAP: &str = r##"<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">
      <rect width="40" height="40" fill="#eeeeee"/>
      <defs><clipPath id="bound"><rect width="30" height="30"/></clipPath></defs>
      <g id="placed" clip-path="url(#bound)" transform="translate(3 4)">
        <path data-ink="stroke" d="M1 1L25 25"/>
        <image href="data:image/png;base64,AA==" x="0" y="0" width="35" height="35"/>
      </g>
    </svg>"##;

    #[test]
    fn dense_compact_ink_is_admitted_but_staging_remains_bounded() {
        assert_eq!(check_ink_budget(std::iter::repeat_n(119, 4_614)), Ok(()));
        assert_eq!(check_ink_budget([MAX_PAGE_INK_POINTS].into_iter()), Ok(()));
        assert_eq!(check_ink_budget([MAX_PAGE_INK_POINTS, 1].into_iter()), Err("samsung_page_limits"));
        assert_eq!(check_ink_budget([usize::MAX].into_iter()), Err("samsung_page_limits"));
        assert_eq!(stage_svg(&" ".repeat(MAX_SVG + 1), true, false).unwrap_err(), "render_limits_exceeded");
    }

    #[test]
    fn ink_top_moves_placed_media_but_keeps_group_coordinates() {
        let (source, _) = stage_svg(OVERLAP, false, false).unwrap();
        assert_eq!(source, OVERLAP);
        let (composite, _) = stage_svg(OVERLAP, true, false).unwrap();
        assert!(composite.find("<image").unwrap() < composite.find("data-ink=").unwrap());
        assert_eq!(composite.matches("id=\"placed\"").count(), 1);
        assert_eq!(composite.matches("transform=\"translate(3 4)\"").count(), 2);
        assert_eq!(composite.matches("clip-path=\"url(#bound)\"").count(), 2);
        assert_eq!(composite.matches("id=\"bound\"").count(), 1);
        assert!(Document::parse(&composite).is_ok());
    }

    #[test]
    fn external_images_and_cross_paper_blending_fail_closed() {
        assert_eq!(stage_svg(&OVERLAP.replace("data:image/png;base64,AA==", "file:///not-a-source"), true, false)
            .unwrap_err(), "samsung_unsupported_picture");
        assert_eq!(stage_svg(&OVERLAP.replace("id=\"placed\"", "style=\"mix-blend-mode:darken\""), true, true)
            .unwrap_err(), "samsung_pdf_blend_unsupported");
    }

    #[test]
    fn only_confirmed_text_fallbacks_are_reported_as_approximation() {
        use TextDiagnosticKind::*;
        assert_eq!(text_approximation([]), Ok(None));
        assert_eq!(text_approximation([&UnsupportedMeasurementStyle, &UnsupportedMeasurementFont, &MissingGlyphs]),
            Ok(Some("samsung_text_approximation")));
        assert_eq!(text_approximation([&MissingGlyphs, &InvalidGeometry]), Err("samsung_incomplete_render"));
        assert_eq!(text_approximation([&UnsupportedTextFrame]), Err("samsung_incomplete_render"));
    }

    #[test]
    fn text_link_keeps_positioned_glyphs_in_both_layer_orders() {
        const LINK: &str = r##"<svg xmlns="http://www.w3.org/2000/svg" width="96" height="40">
          <rect width="96" height="40" fill="#ffffff"/>
          <text font-family="Roboto" font-size="18"><a href="https://example.invalid/">
            <tspan x="7" y="25" fill="#0055ff">Example</tspan>
          </a></text>
        </svg>"##;
        let plain = LINK.replace(r#"<a href="https://example.invalid/">"#, "").replace("</a>", "");
        let fonts = sdocx::fonts::FontBook::default();
        let options = usvg::Options {
            font_resolver: sdocx::fonts::svg_font_resolver(&fonts.database()),
            fontdb: fonts.database(),
            ..Default::default()
        };
        let pixels = |svg: &str, ink_top| {
            let (svg, _) = stage_svg(svg, ink_top, false).unwrap();
            let tree = usvg::Tree::from_str(&svg, &options).unwrap();
            let mut surface = tiny_skia::Pixmap::new(96, 40).unwrap();
            resvg::render(&tree, tiny_skia::Transform::identity(), &mut surface.as_mut());
            surface.take()
        };
        for ink_top in [false, true] {
            let actual = pixels(LINK, ink_top);
            assert!(actual.chunks_exact(4).any(|px| px[0] < 50 && px[2] > 230));
            assert_eq!(actual, pixels(&plain, ink_top));
        }
    }
}
