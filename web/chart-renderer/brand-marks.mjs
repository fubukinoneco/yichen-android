import { throwDiagnosticError } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/diagnostics.mjs';

export function brandMarkFor(node) {
  if (node?.brand !== undefined && node.brand !== null) {
    throwDiagnosticError('Brand capture is not enabled in the offline Android renderer', [{ code: 'safety/brand-disabled', message: 'Brand capture is not enabled in the offline Android renderer' }]);
  }
  return null;
}
export function brandMetadataFor(node) { brandMarkFor(node); return {}; }
export function brandLabelFitWidth(node, width) { brandMarkFor(node); return width; }
export function brandTopRailProblem(node) { brandMarkFor(node); return null; }
export function renderBrandMark(node) { brandMarkFor(node); return ''; }
export async function prepareDiagramBrandMarks(_type, diagram) {
  const visit = (value) => {
    if (!value || typeof value !== 'object') return;
    brandMarkFor(value);
    for (const child of Object.values(value)) visit(child);
  };
  visit(diagram);
}
