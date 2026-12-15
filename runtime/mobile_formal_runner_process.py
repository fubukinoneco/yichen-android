"""Local AgentRunner.process snapshot with PC guards and formal model projection.

Source: vendor/core/beichen_hub/agent/runner.py, AgentRunner.process.
The original module remains immutable. Helpers/permissions/executor are bound
from that same local module, not imported from the desktop checkout.
"""
from __future__ import annotations

import inspect
from types import FunctionType, SimpleNamespace
from core.llm_core.contracts import ChatOutput, Operation
from core.beichen_hub.contracts import LLMInvocationOutcome
from mobile_budget_feedback import project_run_budget
from mobile_formal_context import formal_context_owner
from mobile_image_token_budget import estimate_mobile_request_tokens
from mobile_journal_compaction import (budget_journal_request_context, journal_page_projections,
    journal_page_request_is_paired, minimum_recent_journal_transcript_tokens)
from mobile_provider_input_budget import budget_provider_input
from mobile_formal_tool_projection import project_formal_tools
from mobile_workspace.framework_completion import internalize_framework_silence, project_framework_chat_protocol
from mobile_formal_diagnostics import (
    runner_formal_diagnostic, elapsed_ms, register_runner_request, unregister_request,
    xingshi_detail_debug_enabled, install_xingshi_tool_diagnostics,
)


def _validated_completed_output(invocation):
    if (invocation.outcome != LLMInvocationOutcome.COMPLETED
            or invocation.terminal_event.operation != Operation.CHAT):
        return None
    data = invocation.terminal_event.data
    try:
        return ChatOutput.model_validate({key: data[key] for key in (
            "items", "finish_reason", "provider_response_id", "status", "provider_metadata") if key in data})
    except Exception:
        # Leave malformed, failed and non-chat output to the original adapter.
        return None


def _completed_output_summary(output, was_truncated):
    if output is None:
        return {"output_schema_valid": False, "finish_reason": None,
            "text_bytes": None, "reasoning_bytes": None, "tool_call_count": None,
            "output_actionable": False, "output_truncated": False}
    reason = output.finish_reason
    normalized = reason.strip().casefold().replace("-", "_").replace(" ", "_") if reason else None
    safe_reasons = {"length", "max_completion_tokens", "max_output_tokens", "max_tokens",
        "output_token_limit", "token_limit", "stop", "tool_calls", "function_call",
        "completed", "end_turn", "content_filter", "error", "eos_token", "pause_turn",
        "refusal", "stop_sequence"}
    return {"output_schema_valid": True,
        "finish_reason": normalized if normalized in safe_reasons or normalized is None else "other",
        "text_bytes": sum(len(item.text.encode("utf-8")) for item in output.items if item.kind == "text"),
        "reasoning_bytes": sum(len(item.text.encode("utf-8")) for item in output.items if item.kind == "reasoning"),
        "tool_call_count": sum(item.kind == "tool_call" for item in output.items),
        "output_actionable": any(item.kind == "tool_call" or (item.kind == "text" and item.text.strip())
            for item in output.items), "output_truncated": was_truncated}


def process(self, context: RunContext) -> RunDirective:
    install_xingshi_tool_diagnostics(self)
    lease = self._sessions.acquire(
        run_id=context.run_state.run_id,
        root_event_id=context.root_event.event_id,
        generation=context.generation,
    )
    active_started = time.monotonic()
    candidate_output: Any | None = None
    close_visual_slice = None
    try:
        open_visual_slice = getattr(self._prompt_manager, "android_open_visual_slice", None)
        if open_visual_slice is not None:
            close_visual_slice = open_visual_slice()
        session = lease.session
        formal_owner = formal_context_owner(self, context)
        if formal_owner is not None:
            observed = runner_formal_diagnostic(self, context, session, "observe.begin")
            formal_owner.observe(context)
            runner_formal_diagnostic(self, context, session, "observe.end", duration_ms=elapsed_ms(observed))
        budget_segment = (
            self._budget_controller.ensure_segment(context.run_state.run_id)
            if self._budget_controller is not None
            else None
        )
        if isinstance(session.pending, AgentPendingModelInvocation):
            self._revoke_invocation_grants(session.pending.invocation_id)
            self._record_runner_error(
                context,
                HubRuntimeError(
                    HUB_AGENT_MODEL_INVOCATION_UNCERTAIN,
                    "A model invocation may have been dispatched before recovery.",
                ),
                session,
            )
            self._sessions.delete(lease)
            return self._fail(
                HUB_AGENT_MODEL_INVOCATION_UNCERTAIN,
                "The previous model step has an unknown result and was not repeated.",
                (
                    "Recovery found a durable model-invocation marker for "
                    f"{session.pending.invocation_id}; reconciliation is required."
                ),
            )
        boundary_reason = context.safe_boundary_reason()
        if (
            boundary_reason
            in {"direct_user_interaction", "personality_model_switch", "formal_task_dependency"}
            or (
                boundary_reason == "later_same_path_input"
                and (
                    session.pending is not None
                    or session.model_invocation_count > 0
                )
            )
        ):
            directive = self._yield_at_safe_boundary(
                context,
                lease,
                session,
                output=None,
                reason=boundary_reason,
            )
            if directive is not None:
                if directive.kind == RunDirectiveKind.COMPLETE:
                    self._sessions.delete(lease)
                return directive
        if isinstance(session.pending, AgentPendingTerminalResponse):
            directive = self._publish_terminal_response(
                context,
                session.pending,
            )
            self._sessions.delete(lease)
            return directive
        if isinstance(session.pending, AgentPendingToolBatch):
            tool_started = runner_formal_diagnostic(self, context, session, "tools.begin")
            if formal_owner is not None:
                formal_owner.validate_model_binding(context, session.pending.model_binding)
            session, directive, budget_segment = self._execute_pending_tool_batch(
                context,
                lease,
                session,
                session.pending,
                active_started,
                budget_segment,
            )
            runner_formal_diagnostic(self, context, session, "tools.end", duration_ms=elapsed_ms(tool_started))
            if directive is not None:
                if directive.kind in {
                    RunDirectiveKind.WAIT_FOR_INPUT,
                    RunDirectiveKind.WAIT_FOR_CONFIRMATION,
                }:
                    return self._pause_and_return(
                        lease,
                        session,
                        active_started,
                        directive,
                    )
                if directive.kind == RunDirectiveKind.REQUEUE_AT_SAFE_BOUNDARY:
                    return directive
                self._sessions.delete(lease)
                return directive
        elif session.pending is not None:
            session, directive = self._resume_pending(
                context,
                lease,
                session,
            )
            if directive is not None:
                if directive.kind in {
                    RunDirectiveKind.WAIT_FOR_INPUT,
                    RunDirectiveKind.WAIT_FOR_CONFIRMATION,
                }:
                    return self._pause_and_return(
                        lease,
                        session,
                        active_started,
                        directive,
                    )
                if directive.kind == RunDirectiveKind.REQUEUE_AT_SAFE_BOUNDARY:
                    return directive
                self._sessions.delete(lease)
                return directive
        elif context.trigger_event.event_type.value == "interaction_response":
            return self._protocol_failure(
                context,
                lease,
                session,
                "An interaction response arrived without pending agent state.",
            )

        while True:
            context.raise_if_cancelled()
            boundary_reason = context.safe_boundary_reason()
            if (
                boundary_reason
                in {"direct_user_interaction", "personality_model_switch", "formal_task_dependency"}
                or (
                    boundary_reason == "later_same_path_input"
                    and session.model_invocation_count > 0
                )
            ):
                directive = self._yield_at_safe_boundary(
                    context,
                    lease,
                    session,
                    output=None,
                    reason=boundary_reason,
                )
                if directive is not None:
                    if directive.kind == RunDirectiveKind.COMPLETE:
                        self._sessions.delete(lease)
                    return directive
            pending_journal_pages = journal_page_projections(session.transcript)
            session = self._compact_session_transcript(lease, session)
            limit = self._check_limits(session, active_started)
            if limit is not None:
                self._sessions.delete(lease)
                return limit

            invocation_id = new_invocation_id()
            runner_formal_diagnostic(self, context, session, "resolve.begin", invocation_id)
            primary_route, frozen_model_binding = (
                self._resolve_primary_model(context) if formal_owner is None
                else formal_owner.resolve_primary_model(context)
            )
            context.advance_phase(
                HubRunPhase.LOADING_CONTEXT,
                current_invocation_id=invocation_id,
            )
            context.advance_phase(
                HubRunPhase.RENDERING_PROMPT,
                current_invocation_id=invocation_id,
            )
            frozen_started = runner_formal_diagnostic(self, context, session, "freeze.begin", invocation_id)
            frozen_prompt = self._prompt_manager.freeze(
                root_event=context.root_event,
                trigger_event=context.trigger_event,
                run_id=context.run_state.run_id,
                logical_work_thread=context.logical_work_thread,
                invocation_id=invocation_id,
                prior_messages=session.prior_history,
                continuation_messages=session.transcript,
                current_information=context.model_visible_information,
                model_binding=frozen_model_binding,
                auxiliary_attention=context.is_auxiliary_attention(),
                safe_boundary_checkpoint=session.safe_boundary_checkpoint,
                apply_requested_work_mode=(session.model_invocation_count == 0),
                model_invocation_count=session.model_invocation_count,
                max_model_invocations=(self.config.max_model_invocations),
                tool_call_count=session.tool_call_count,
                tool_progress_notice_threshold=(
                    self.config.tool_progress_notice_threshold
                ),
                planning_prompt_remaining_invocations=(
                    self.config.planning_prompt_remaining_invocations
                ),
                runtime_generation=context.generation,
                handoff_source_run_id=(
                    session.handoff_source_run_id
                    if self._can_restore_handoff_disclosures(context, session)
                    else None
                ),
                handoff_receipt_ids=session.handoff_disclosure_receipt_ids,
            )
            if formal_owner is not None:
                runner_formal_diagnostic(self, context, session, "freeze.end", invocation_id,
                    duration_ms=elapsed_ms(frozen_started))
                projected_started = runner_formal_diagnostic(self, context, session, "projection.begin", invocation_id)
                frozen_prompt = formal_owner.project(context, frozen_prompt, self._prompt_manager)
                frozen_prompt = project_formal_tools(context, frozen_prompt, self._prompt_manager)
                runner_formal_diagnostic(self, context, session, "projection.end", invocation_id,
                    duration_ms=elapsed_ms(projected_started), prior_message_count=len(frozen_prompt.prior_messages),
                    continuation_message_count=len(frozen_prompt.continuation_messages),
                    tool_schema_count=len(frozen_prompt.capability_catalog.tools))
            chat_prompt = project_framework_chat_protocol(self._prompt_manager, frozen_prompt, context)
            framework_chat_protocol = chat_prompt is not frozen_prompt
            frozen_prompt = project_run_budget(self._prompt_manager, chat_prompt, context, budget_segment,
                first_invocation=session.model_invocation_count == 0)
            input_budget_tokens = (
                self.config.max_context_tokens
                - self.config.reserved_output_tokens
            )
            frozen_transcript = [
                *frozen_prompt.prior_messages,
                *frozen_prompt.continuation_messages,
            ]
            minimum_transcript_tokens = minimum_recent_transcript_tokens(
                frozen_transcript
            )
            frozen_prompt = self._prompt_manager.trim_context_to_fit(
                frozen_prompt,
                lambda messages: (
                    estimate_request_tokens(
                        messages, frozen_prompt.capability_catalog.tools
                    ) + minimum_transcript_tokens <= self.config.max_context_tokens
                ),
            )
            context_budget = budget_request_context(
                fixed_messages=frozen_prompt.fixed_messages,
                transcript=[
                    *frozen_prompt.prior_messages,
                    *frozen_prompt.continuation_messages,
                ],
                tools=frozen_prompt.capability_catalog.tools,
                max_context_tokens=self.config.max_context_tokens,
                reserved_output_tokens=self.config.reserved_output_tokens,
                max_transcript_bytes=self.config.max_transcript_bytes,
                target_ratio=self.config.compaction_target_ratio,
            )
            session = self._apply_frozen_history_compaction(
                lease,
                session,
                context_token_budget=context_budget.transcript_budget_tokens,
            )
            compacted_prompt = self._prompt_manager.bind_compacted_history(
                frozen_prompt,
                session.prior_history,
                session.transcript,
            )
            if compacted_prompt is not frozen_prompt:
                # Compaction can restore formal records hidden by live-source
                # deduplication, increasing the fixed prompt after its first trim.
                retained_history = [
                    *compacted_prompt.prior_messages,
                    *compacted_prompt.continuation_messages,
                ]
                frozen_prompt = self._prompt_manager.trim_context_to_fit(
                    compacted_prompt,
                    lambda messages: estimate_request_tokens(
                        [*messages, *retained_history],
                        compacted_prompt.capability_catalog.tools,
                    ) <= self.config.max_context_tokens,
                )
                context_budget = budget_request_context(
                    fixed_messages=frozen_prompt.fixed_messages,
                    transcript=[
                        *frozen_prompt.prior_messages,
                        *frozen_prompt.continuation_messages,
                    ],
                    tools=frozen_prompt.capability_catalog.tools,
                    max_context_tokens=self.config.max_context_tokens,
                    reserved_output_tokens=self.config.reserved_output_tokens,
                    max_transcript_bytes=self.config.max_transcript_bytes,
                    target_ratio=self.config.compaction_target_ratio,
                )
            if not context_budget.fits:
                runner_formal_diagnostic(self, context, session, "budget.reject", invocation_id,
                    reject_point="context_projection", failure_code=HUB_AGENT_CONTEXT_LIMIT_EXCEEDED,
                    estimated_request_tokens=context_budget.estimated_request_tokens,
                    input_budget_tokens=context_budget.input_budget_tokens, fixed_tokens=context_budget.fixed_tokens,
                    transcript_tokens=context_budget.compaction.estimated_tokens,
                    input_limit_tokens=self.config.max_context_tokens,
                    reserved_output_tokens=self.config.reserved_output_tokens)
                self._sessions.delete(lease)
                return self._fail(
                    HUB_AGENT_CONTEXT_LIMIT_EXCEEDED,
                    "The task context could not fit in the selected model window.",
                    "The rendered prompt, tool schemas, and continuation exceeded the configured context budget.",
                )
            preview_started = runner_formal_diagnostic(self, context, session, "provider_preview.begin", invocation_id)
            provider_budget = budget_provider_input(
                self._gateway, self._prompt_manager, frozen_prompt,
                lambda preview: build_agent_request(
                    root_event=context.root_event,
                    run_id=context.run_state.run_id,
                    assembly=preview,
                    model_route=primary_route,
                ),
                self.config, formal_owner=formal_owner, context=context,
            )
            runner_formal_diagnostic(self, context, session, "provider_preview.end", invocation_id,
                duration_ms=elapsed_ms(preview_started))
            frozen_prompt = provider_budget.frozen
            captions = getattr(self._prompt_manager, "android_journal_captions", None)
            if not journal_page_request_is_paired(provider_budget.request.input.messages,
                    expected=pending_journal_pages, frozen=frozen_prompt, max_bytes=self.config.max_transcript_bytes,
                    pending_deliveries=session.pending_tool_result_deliveries, run_id=session.run_id,
                    captioned=None if captions is None or not pending_journal_pages else
                        captions(session.run_id, invocation_id)):
                self._sessions.delete(lease)
                return self._fail(
                    HUB_AGENT_CONTEXT_LIMIT_EXCEEDED,
                    "The newly read page and its tool results could not stay together in the model context.",
                    "Read the same page again at a smaller size. Do not repeat tools that already ran.",
                )
            # Only the selected view is persisted. Preview and dispatch retain
            # the same request ID/input; the original manager owns its snapshot.
            assembly = self._prompt_manager.assemble_frozen(frozen_prompt)
            request = provider_budget.request.model_copy(update={"metadata": {
                **provider_budget.request.metadata,
                "beichen_snapshot_id": assembly.snapshot.snapshot_id,
            }})
            provider_input = provider_budget.provider_input
            assembly_request_tokens = provider_budget.assembly_tokens
            estimated_request_tokens = provider_budget.tokens
            runner_formal_diagnostic(self, context, session, "budget.ready", invocation_id,
                estimated_request_tokens=estimated_request_tokens, assembly_request_tokens=assembly_request_tokens,
                provider_input_tokens=provider_input.tokens if provider_input is not None else None,
                provider_input_bytes=provider_input.input_bytes if provider_input is not None else None,
                provider_input_compacted=provider_budget.compacted,
                input_limit_tokens=self.config.max_context_tokens, input_budget_tokens=input_budget_tokens,
                remaining_input_tokens=max(0, input_budget_tokens - estimated_request_tokens),
                reserved_output_tokens=self.config.reserved_output_tokens,
                fixed_tokens=context_budget.fixed_tokens, transcript_tokens=context_budget.compaction.estimated_tokens)
            self._recorder.record_process_event(
                {
                    "event": "agent.context_budget",
                    "run_id": session.run_id,
                    "estimated_request_tokens": estimated_request_tokens,
                    "assembly_request_tokens": assembly_request_tokens,
                    "provider_input_tokens": provider_input.tokens if provider_input is not None else None,
                    "provider_input_bytes": provider_input.input_bytes if provider_input is not None else None,
                    "provider_input_pre_compaction_tokens": provider_budget.original_provider_tokens,
                    "provider_input_compacted": provider_budget.compacted,
                    "input_budget_tokens": input_budget_tokens,
                    "input_limit_tokens": self.config.max_context_tokens,
                    "remaining_input_tokens": max(
                        0, input_budget_tokens - estimated_request_tokens
                    ),
                    "reserved_output_tokens": self.config.reserved_output_tokens,
                    "tool_call_count": session.tool_call_count,
                    "tool_call_limit": (
                        self.config.max_tool_calls
                        if self.config.max_tool_calls >= 0
                        else None
                    ),
                    "remaining_tool_calls": (
                        max(0, self.config.max_tool_calls - session.tool_call_count)
                        if self.config.max_tool_calls >= 0
                        else None
                    ),
                    "tool_schema_tokens": max(
                        0,
                        estimate_request_tokens(
                            frozen_prompt.fixed_messages,
                            frozen_prompt.capability_catalog.tools,
                        )
                        - estimate_request_tokens(
                            frozen_prompt.fixed_messages,
                            (),
                        ),
                    ),
                }
            )
            if estimated_request_tokens > self.config.max_context_tokens:
                runner_formal_diagnostic(self, context, session, "budget.reject", invocation_id,
                    reject_point="provider_input", failure_code=HUB_AGENT_CONTEXT_LIMIT_EXCEEDED,
                    estimated_request_tokens=estimated_request_tokens,
                    provider_input_tokens=provider_input.tokens if provider_input is not None else None,
                    input_limit_tokens=self.config.max_context_tokens)
                self._sessions.delete(lease)
                return self._fail(
                    HUB_AGENT_CONTEXT_LIMIT_EXCEEDED,
                    "The task context could not fit in the selected model window.",
                    "The final rendered provider request exceeded the configured context budget.",
                )
            boundary_reason = context.begin_effect()
            if boundary_reason is not None:
                directive = self._yield_at_safe_boundary(
                    context,
                    lease,
                    session,
                    output=None,
                    reason=boundary_reason,
                )
                if directive is not None:
                    if directive.kind == RunDirectiveKind.COMPLETE:
                        self._sessions.delete(lease)
                    return directive
            model_budget_reservation = None
            if self._budget_controller is not None and budget_segment is not None:
                budget_outcome = self._budget_controller.reserve_model_invocation(
                    budget_segment,
                    operation_id=invocation_id,
                    estimated_active_milliseconds=(
                        self._model_invocation_timeout_milliseconds
                    ),
                    estimated_input_tokens=estimated_request_tokens,
                    estimated_output_tokens=(
                        self._budget_controller.model_output_token_estimate
                    ),
                    renewal=self._budget_renewal_context(
                        budget_segment,
                        session,
                        "continue with the next model judgment",
                    ),
                )
                budget_segment = budget_outcome.segment
                if not budget_outcome.reserved:
                    self._sessions.delete(lease)
                    return self._budget_failure_directive(
                        budget_outcome.kind,
                        resource="model invocation",
                    )
                model_budget_reservation = budget_outcome.reservation
            consumed_transcript = consume_page_capture_model_messages(
                session.transcript
            )
            if len(consumed_transcript) != len(session.transcript):
                session = self._save(
                    lease,
                    session.model_copy(update={"transcript": consumed_transcript}),
                )
            pending_model = AgentPendingModelInvocation(
                invocation_id=invocation_id,
                channel_id=primary_route.channel_id,
                model_id=primary_route.model_id,
                budget_reservation_id=(
                    model_budget_reservation.reservation_id
                    if model_budget_reservation is not None
                    else None
                ),
            )
            try:
                session = self._save(
                    lease,
                    session.model_copy(
                        update={
                            "model_invocation_count": (
                                session.model_invocation_count + 1
                            ),
                            "pending": pending_model,
                        }
                    ),
                )
            except Exception:
                if (
                    self._budget_controller is not None
                    and model_budget_reservation is not None
                ):
                    self._budget_controller.release(model_budget_reservation)
                raise

            context.advance_phase(
                HubRunPhase.CALLING_MODEL,
                current_invocation_id=invocation_id,
            )
            invocation_started = time.monotonic()
            register_runner_request(self, context, request, invocation_id)
            runner_formal_diagnostic(self, context, session, "model.begin", invocation_id)
            try:
                invocation = self._invoke_primary(
                    context=context,
                    request=request,
                    invocation_id=invocation_id,
                )
            except HubRuntimeError as exc:
                if exc.code in {"HUB-LLM-SUBMIT-FAILED", "HUB-LLM-GATEWAY-NOT-RUNNING"}:
                    unregister_request(request.request_id)
                runner_formal_diagnostic(self, context, session, "model.failed", invocation_id,
                    failure_code=exc.code, duration_ms=elapsed_ms(invocation_started))
                self._revoke_invocation_grants(invocation_id)
                if (
                    self._budget_controller is not None
                    and model_budget_reservation is not None
                ):
                    uncertain = self._budget_controller.mark_uncertain(
                        model_budget_reservation
                    )
                    budget_segment = BudgetSegment(
                        run_id=budget_segment.run_id,
                        account=uncertain.account,
                        grant=budget_segment.grant,
                    )
                if exc.code == HUB_LLM_RUN_CANCELLED:
                    context.raise_if_cancelled()
                if exc.code == HUB_LLM_INVOCATION_TIMEOUT:
                    self._sessions.delete(lease)
                    return self._time_out(
                        HUB_LLM_INVOCATION_TIMEOUT,
                        "The model invocation timed out.",
                        exc.message,
                    )
                raise
            invocation_active_milliseconds = max(
                1, int((time.monotonic() - invocation_started) * 1_000)
            )
            runner_formal_diagnostic(self, context, session, "model.end", invocation_id,
                duration_ms=invocation_active_milliseconds, outcome=invocation.outcome.value)
            if invocation.outcome != LLMInvocationOutcome.COMPLETED:
                self._revoke_invocation_grants(invocation_id)
                budget_segment = self._settle_model_budget(
                    model_budget_reservation,
                    budget_segment,
                    estimated_request_tokens=estimated_request_tokens,
                    active_milliseconds=invocation_active_milliseconds,
                    output=None,
                    terminal_usage=invocation.terminal_event.usage,
                )
                session = self._save(
                    lease,
                    session.model_copy(update={"pending": None}),
                )
                context.raise_if_cancelled()
                self._sessions.delete(lease)
                return self._fail(
                    HUB_AGENT_MODEL_FAILED,
                    "The model could not complete the task.",
                    self._model_failure_detail(invocation),
                    model_failure_diagnostic=(
                        self._model_failure_diagnostic(invocation)
                    ),
                )
            try:
                delivered_execution_ids = self._mark_provider_deliveries(
                    request,
                    invocation,
                    session.pending_tool_result_deliveries,
                )
            except Exception:
                self._revoke_invocation_grants(invocation_id)
                raise
            if delivered_execution_ids:
                session = self._save(
                    lease,
                    session.model_copy(
                        update={
                            "pending_tool_result_deliveries": [
                                source
                                for source in session.pending_tool_result_deliveries
                                if source.execution_id
                                not in delivered_execution_ids
                            ]
                        }
                    ),
                )
            active_limit = self._check_active_deadline(
                session,
                active_started,
            )
            if active_limit is not None:
                self._revoke_invocation_grants(invocation_id)
                self._sessions.delete(lease)
                return active_limit

            context.advance_phase(
                HubRunPhase.PROCESSING_MODEL_OUTPUT,
                current_invocation_id=invocation_id,
            )
            try:
                typed_output = _validated_completed_output(invocation)
                truncated = typed_output is not None and _provider_output_was_truncated(
                    SimpleNamespace(provider_finish_reason=typed_output.finish_reason))
                actionable = typed_output is not None and any(item.kind == "tool_call"
                    or item.kind == "text" and item.text.strip() for item in typed_output.items)
                if xingshi_detail_debug_enabled():
                    summary = _completed_output_summary(typed_output, truncated)
                    runner_formal_diagnostic(self, context, session, "model.output", invocation_id,
                        text_bytes=summary["text_bytes"], reasoning_bytes=summary["reasoning_bytes"],
                        output_tool_call_count=summary["tool_call_count"],
                        output_schema_valid=summary["output_schema_valid"],
                        output_actionable=summary["output_actionable"], output_truncated=summary["output_truncated"])
                    try:
                        self._recorder.record_process_event({"event": "agent.model_output_classified",
                            "run_id": context.run_state.run_id, "invocation_id": invocation_id, **summary})
                    except Exception:
                        pass
                # A valid reasoning-only length result has no ModelOutput. Do not
                # invent an actionable answer, retry, or hide a schema failure.
                output = (None if truncated and not actionable
                    else adapt_chat_invocation(invocation))
                if framework_chat_protocol and output is not None and not truncated:
                    output = internalize_framework_silence(output, invocation.terminal_event)
            except Exception:
                self._revoke_invocation_grants(invocation_id)
                budget_segment = self._settle_model_budget(
                    model_budget_reservation,
                    budget_segment,
                    estimated_request_tokens=estimated_request_tokens,
                    active_milliseconds=invocation_active_milliseconds,
                    output=None,
                    terminal_usage=invocation.terminal_event.usage,
                )
                session = self._save(
                    lease,
                    session.model_copy(
                        update={
                            "pending": None,
                            "safe_boundary_checkpoint": None,
                        }
                    ),
                )
                raise
            if truncated:
                self._revoke_invocation_grants(invocation_id)
                budget_segment = self._settle_model_budget(
                    model_budget_reservation,
                    budget_segment,
                    estimated_request_tokens=estimated_request_tokens,
                    active_milliseconds=invocation_active_milliseconds,
                    output=output,
                    terminal_usage=invocation.terminal_event.usage,
                )
                session = self._save(
                    lease,
                    session.model_copy(
                        update={
                            "pending": None,
                            "safe_boundary_checkpoint": None,
                        }
                    ),
                )
                context.raise_if_cancelled()
                return self._protocol_failure(
                    context,
                    lease,
                    session,
                    "The model output reached its token limit before a complete result.",
                    invocation_id=invocation_id,
                )
            candidate_output = output
            budget_segment = self._settle_model_budget(
                model_budget_reservation,
                budget_segment,
                estimated_request_tokens=estimated_request_tokens,
                active_milliseconds=invocation_active_milliseconds,
                output=output,
                terminal_usage=invocation.terminal_event.usage,
            )
            context.raise_if_cancelled()
            artifact_items = project_llm_artifacts(
                invocation.terminal_event.artifacts
            )
            directive = self._yield_at_safe_boundary(
                context,
                lease,
                session,
                output=output,
            )
            if directive is not None:
                self._revoke_invocation_grants(invocation_id)
                if directive.kind == RunDirectiveKind.COMPLETE:
                    self._sessions.delete(lease)
                return directive
            self._record_model_thought(
                context=context,
                output=output,
                invocation_id=invocation_id,
                route=primary_route,
                observed_at=invocation.terminal_event.timestamp,
            )
            self._recorder.record_model_output(
                root_event=context.root_event,
                run_id=context.run_state.run_id,
                output=output,
                work_mode_id=assembly.work_mode.definition.mode_id,
            )

            if output.next_action in {
                ModelNextAction.WAIT_FOR_INPUT,
                ModelNextAction.WAIT_FOR_CONFIRMATION,
            }:
                self._revoke_invocation_grants(invocation_id)
                if not self._supports_interaction_response(context.root_event):
                    self._sessions.delete(lease)
                    return self._fail(
                        HUB_AGENT_PROTOCOL_INVALID,
                        "This conversation cannot accept an interaction response.",
                        "The source cannot provide typed interaction responses.",
                    )
                if artifact_items:
                    context.publish(
                        HubResponseKind.PROGRESS,
                        artifact_items,
                        emission_key=(
                            f"model:{invocation_id}:interaction-artifacts"
                        ),
                    )
                session, directive = self._wait_from_model_output(
                    context,
                    lease,
                    session,
                    output,
                )
                return self._pause_and_return(
                    lease,
                    session,
                    active_started,
                    directive,
                )

            try:
                assistant_message = model_output_to_assistant_message(output)
            except HubRuntimeError as exc:
                self._revoke_invocation_grants(invocation_id)
                return self._protocol_failure(
                    context,
                    lease,
                    session,
                    exc.message,
                    invocation_id=invocation_id,
                )
            if output.next_action == ModelNextAction.FINAL:
                self._revoke_invocation_grants(invocation_id)
                kind, items = project_model_output_items(
                    output,
                    publish_progress_candidates=(
                        self.config.publish_progress_candidates
                    ),
                )
                # The Android view does not display blank text. It must not count
                # as a final result, but real text and artifacts still qualify.
                items = [item for item in items if not isinstance(item, ResponseTextItem) or item.text.strip()]
                items.extend(artifact_items)
                if kind != HubResponseKind.FINAL:
                    return self._protocol_failure(
                        context,
                        lease,
                        session,
                        "The final model output contained no public result.",
                        invocation_id=invocation_id,
                    )
                if not items:
                    if _formal_input_is_isolated(context):
                        return self._protocol_failure(
                            context,
                            lease,
                            session,
                            "A formal task requires a public terminal result for its outbox.",
                            invocation_id=invocation_id,
                        )
                    if not has_internal_final_message(output):
                        return self._protocol_failure(
                            context,
                            lease,
                            session,
                            "The final model output contained no public or internal result.",
                            invocation_id=invocation_id,
                        )
                    context.advance_phase(
                        HubRunPhase.FINALIZING,
                        current_invocation_id=invocation_id,
                    )
                    self._sessions.delete(lease)
                    return RunDirective(kind=RunDirectiveKind.COMPLETE)
                metadata = (
                    {
                        "formal_prompt_bundle_hash": (
                            assembly.snapshot.prompt_bundle_hash
                        ),
                        "formal_system_prompt_hash": (
                            assembly.snapshot.system_prompt_hash
                        ),
                    }
                    if _formal_input_is_isolated(context)
                    else {}
                )
                pending_terminal = AgentPendingTerminalResponse(
                    invocation_id=invocation_id,
                    items=items,
                    metadata=metadata,
                    emission_key=f"model:{invocation_id}:final",
                )
                session = self._save(
                    lease,
                    session.model_copy(update={"pending": pending_terminal}),
                )
                directive = self._publish_terminal_response(
                    context,
                    pending_terminal,
                )
                self._sessions.delete(lease)
                return directive

            calls = [
                item for item in output.items if isinstance(item, ToolCallItem)
            ]
            if not calls:
                self._revoke_invocation_grants(invocation_id)
                return self._protocol_failure(
                    context,
                    lease,
                    session,
                    "The model requested tool execution without tool calls.",
                    invocation_id=invocation_id,
                )
            if _tool_execution_is_forbidden(context):
                self._revoke_invocation_grants(invocation_id)
                return self._protocol_failure(
                    context,
                    lease,
                    session,
                    (
                        "The frozen formal analysis policy forbids "
                        "all model-requested tool execution."
                    ),
                    invocation_id=invocation_id,
                )

            progress_kind, progress_items = project_model_output_items(
                output,
                publish_progress_candidates=(
                    self.config.publish_progress_candidates
                ),
            )
            progress_items.extend(artifact_items)
            if progress_items:
                published = context.publish(
                    progress_kind,
                    progress_items,
                    emission_key=f"model:{invocation_id}:progress",
                )
                if (
                    published is not None
                    and all(isinstance(item, ResponseTextItem) for item in progress_items)
                    and all(
                        not isinstance(item, AssistantMessageItem)
                        or item.visibility == "public"
                        for item in output.items
                    )
                ):
                    assistant_message = assistant_message.model_copy(
                        update={"context_source_information_id": published.response_id}
                    )

            try:
                tool_context = self._tool_context(
                    context,
                    assembly,
                    invocation_id=invocation_id,
                )
            except Exception:
                self._revoke_invocation_grants(invocation_id)
                raise
            invalid_input_mix = self._invalid_request_input_mix(
                calls,
                assembly,
            )
            if invalid_input_mix:
                batch = self._capability_executor.reject_ordered(
                    calls,
                    catalog=assembly.capability_catalog,
                    context=tool_context,
                    status=ToolExecutionStatus.FAILED,
                    code=HUB_AGENT_PROTOCOL_INVALID,
                    message=invalid_input_mix,
                )
                self._revoke_invocation_grants(invocation_id)
                session = self._append_tool_results(
                    context,
                    lease,
                    session.model_copy(
                        update={
                            "transcript": [
                                *session.transcript,
                                assistant_message,
                            ]
                        }
                    ),
                    calls,
                    batch.results,
                )
                return self._protocol_failure(
                    context,
                    lease,
                    session,
                    invalid_input_mix,
                    invocation_id=invocation_id,
                )

            if (
                self.config.max_tool_calls >= 0
                and session.tool_call_count + len(calls)
                > self.config.max_tool_calls
            ):
                batch = self._capability_executor.reject_ordered(
                    calls,
                    catalog=assembly.capability_catalog,
                    context=tool_context,
                    status=ToolExecutionStatus.TIMED_OUT,
                    code=HUB_AGENT_TOOL_BUDGET_EXCEEDED,
                    message="The agent tool-call budget was exhausted.",
                )
                self._revoke_invocation_grants(invocation_id)
                session = self._append_tool_results(
                    context,
                    lease,
                    session.model_copy(
                        update={
                            "transcript": [
                                *session.transcript,
                                assistant_message,
                            ]
                        }
                    ),
                    calls,
                    batch.results,
                )
                self._sessions.delete(lease)
                return self._time_out(
                    HUB_AGENT_TOOL_BUDGET_EXCEEDED,
                    "The task used too many tool calls.",
                    "The configured tool-call budget was exhausted.",
                )

            session = self._save(
                lease,
                session.model_copy(
                    update={
                        "transcript": [
                            *session.transcript,
                            assistant_message,
                        ],
                        "tool_call_count": (session.tool_call_count + len(calls)),
                        "pending": AgentPendingToolBatch(
                            invocation_id=invocation_id,
                            calls=calls,
                            catalog=assembly.capability_catalog,
                            work_mode=assembly.work_mode,
                            provider_invocation_admitted_at=(
                                pending_model.prepared_at
                            ),
                            model_binding=frozen_model_binding,
                            provider_model_generation=context.generation,
                        ),
                    }
                ),
            )
            pending_batch = session.pending
            if not isinstance(pending_batch, AgentPendingToolBatch):
                raise AssertionError("pending tool batch was not saved")
            session, directive, budget_segment = self._execute_pending_tool_batch(
                context,
                lease,
                session,
                pending_batch,
                active_started,
                budget_segment,
            )
            if directive is not None:
                if directive.kind in {
                    RunDirectiveKind.WAIT_FOR_INPUT,
                    RunDirectiveKind.WAIT_FOR_CONFIRMATION,
                }:
                    return self._pause_and_return(
                        lease,
                        session,
                        active_started,
                        directive,
                    )
                if directive.kind == RunDirectiveKind.REQUEUE_AT_SAFE_BOUNDARY:
                    return directive
                self._sessions.delete(lease)
                return directive
            candidate_output = None
    except RunSafeBoundaryRequested as exc:
        directive = self._yield_at_safe_boundary(
            context,
            lease,
            lease.session,
            output=candidate_output,
            reason=exc.reason,
        )
        if directive is None:
            raise
        if directive.kind == RunDirectiveKind.COMPLETE:
            self._sessions.delete(lease)
        return directive
    except RunCancelledError:
        try:
            self._sessions.delete(lease)
        except HubRuntimeError:
            pass
        raise
    except HubRuntimeError as exc:
        runner_formal_diagnostic(self, context, lease.session, "runner.failed", failure_code=exc.code)
        if context.is_cancelled():
            raise RunCancelledError("run generation is no longer active") from exc
        self._record_runner_error(
            context,
            exc,
            lease.session,
        )
        try:
            self._sessions.delete(lease)
        except HubRuntimeError:
            pass
        if exc.code in {
            HUB_AGENT_ACTIVE_TIME_EXCEEDED,
            HUB_AGENT_MODEL_BUDGET_EXCEEDED,
            HUB_AGENT_TOOL_BUDGET_EXCEEDED,
            HUB_AGENT_TOOL_FAILURE_LIMIT,
            HUB_AGENT_TRANSCRIPT_LIMIT,
            HUB_CAPABILITY_EXECUTION_TIMEOUT,
            HUB_LLM_INVOCATION_TIMEOUT,
        }:
            return self._time_out(
                exc.code,
                "The task exceeded an execution limit.",
                exc.message,
            )
        return self._fail(
            exc.code,
            "The task could not be completed.",
            exc.message,
        )
    except Exception as exc:
        if context.is_cancelled():
            raise RunCancelledError("run generation is no longer active") from exc
        self._record_runner_error(
            context,
            exc,
            lease.session,
        )
        try:
            self._sessions.delete(lease)
        except HubRuntimeError:
            pass
        return self._fail(
            HUB_AGENT_PROTOCOL_INVALID,
            "The task could not be completed.",
            f"{type(exc).__name__}: {exc}",
        )
    finally:
        try:
            self._sessions.release(lease)
        finally:
            if close_visual_slice is not None:
                close_visual_slice()


def bind_formal_process(original):
    if tuple(inspect.signature(original).parameters) != ("self", "context"):
        raise RuntimeError("mobile.formal.process_contract_changed")
    if original.__closure__ is not None or process.__closure__ is not None:
        raise RuntimeError("mobile.formal.process_closure_changed")
    namespace = dict(original.__globals__)
    namespace["project_run_budget"] = project_run_budget
    namespace["formal_context_owner"] = formal_context_owner
    namespace["budget_provider_input"] = budget_provider_input
    namespace["budget_request_context"] = budget_journal_request_context
    namespace["estimate_request_tokens"] = estimate_mobile_request_tokens
    namespace["minimum_recent_transcript_tokens"] = minimum_recent_journal_transcript_tokens
    namespace["journal_page_projections"] = journal_page_projections
    namespace["journal_page_request_is_paired"] = journal_page_request_is_paired
    namespace["project_formal_tools"] = project_formal_tools
    namespace["runner_formal_diagnostic"] = runner_formal_diagnostic
    namespace["elapsed_ms"] = elapsed_ms
    namespace["register_runner_request"] = register_runner_request
    namespace["unregister_request"] = unregister_request
    namespace["_validated_completed_output"] = _validated_completed_output
    namespace["_completed_output_summary"] = _completed_output_summary
    namespace["project_framework_chat_protocol"] = project_framework_chat_protocol
    namespace["internalize_framework_silence"] = internalize_framework_silence
    namespace["xingshi_detail_debug_enabled"] = xingshi_detail_debug_enabled
    namespace["install_xingshi_tool_diagnostics"] = install_xingshi_tool_diagnostics
    namespace["SimpleNamespace"] = SimpleNamespace
    original_consume = namespace.get("consume_page_capture_model_messages")
    if (not callable(original_consume)
            or tuple(inspect.signature(original_consume).parameters) != ("messages",)):
        raise RuntimeError("mobile.formal.image_consume_contract_changed")

    def consume_images(messages):
        # The trusted phone adapter installs after this static process is bound.
        # Read only its existing consumption hook, not the cloned namespace.
        return original.__globals__["consume_page_capture_model_messages"](messages)

    namespace["consume_page_capture_model_messages"] = consume_images
    function = FunctionType(process.__code__, namespace, "process",
                            process.__defaults__)
    function.__kwdefaults__ = process.__kwdefaults__
    function.__annotations__ = original.__annotations__
    return function

