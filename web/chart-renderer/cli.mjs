import { softwareNoticesHtml } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/software-notices.mjs';
import { applyTemplate, renderCards, esc } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/utils.mjs';
import { validateSchema } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/validator.mjs';
import { validateEngineeringProfile } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/engineering-profiles.mjs';
import { resolveLocale, translateMessage, registerLocale, localeDiagnostics } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/i18n.mjs';
import { throwDiagnosticError, throwDiagnosticProblems, recordDiagnostic } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/diagnostics.mjs';
import fs from 'node:fs';
import { prepareDiagramBrandMarks } from './brand-marks.mjs';

let current = null;
let rendered = null;
export function beginNative(diagram) { current = diagram; rendered = null; }
export function finishNative() {
  if (!rendered) throw new Error('Fixed renderer did not produce a document');
  return rendered;
}
export function clearNative() { current = null; rendered = null; }

function rejectRepositoryEvidence(value) {
  if (!value || typeof value !== 'object') return;
  if (value.repository || (Array.isArray(value.sources) && value.sources.length)) {
    throwDiagnosticError('Repository evidence cannot be verified in the offline Android renderer', [{ code: 'repository-evidence/unavailable', message: 'A phone renderer cannot verify Git objects; repository evidence is not accepted' }]);
  }
  for (const child of Object.values(value)) rejectRepositoryEvidence(child);
}

export function loadDiagram({ diagramType }) {
  if (!current || current.diagram_type !== diagramType) throw new Error('Native renderer request mismatch');
  const diagram = current;
  if (diagram.meta?.output !== 'native.html') {
    throwDiagnosticError('Only the fixed native.html output is accepted', [{ code: 'output/fixed-path', message: 'Authored file output paths are unavailable on Android' }]);
  }
  validateSchema(diagramType, diagram);
  applyLocaleTranslations(diagramType, diagram);
  validateCrossCollectionContracts(diagramType, diagram);
  validateEngineeringProfile(diagramType, diagram);
  rejectRepositoryEvidence(diagram);
  const template = fs.readFileSync('/archify/assets/template.html', 'utf8').replace('</head>', `${softwareNoticesHtml}\n</head>`);
  return { diagram, template, outPath: 'native.html', sourceEvidence: null };
}

export async function loadDiagramWithBrandMarks(options) {
  const loaded = loadDiagram(options);
  await prepareDiagramBrandMarks(options.diagramType, loaded.diagram);
  return loaded;
}

export function writeDiagram({ template, meta, svg, cards, sourceEvidence = null }) {
  if (rendered) throw new Error('A fixed render must produce exactly one document');
  rendered = applyTemplate(template, { title: meta.title, subtitle: meta.subtitle, svg, cards: renderCards(cards), locale: meta.locale, visualPreset: meta.visual_preset || 'classic', sourceEvidence });
}
