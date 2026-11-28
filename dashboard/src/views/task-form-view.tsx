"use client";

import { useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";

import { PageHeader } from "@/components/page-header";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, Select, Textarea } from "@/components/ui/input";
import { useCreateTask } from "@/hooks/queries";
import { OS_TYPES, taskFormSchema, type TaskFormInput, type TaskFormValues } from "@/lib/schemas";
import { TASK_FORM_DEFAULTS, mapServerProblems, toSubmission } from "@/lib/task-form";
import { titleCase } from "@/lib/format";
import { toApiError } from "@/services/api";

const FIELD_NAMES = Object.keys(TASK_FORM_DEFAULTS);

function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {hint && !error ? <p id={`${id}-hint`} className="text-xs text-muted-foreground">{hint}</p> : null}
      {error ? (
        <p id={`${id}-error`} role="alert" className="text-xs text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function TaskFormView() {
  const router = useRouter();
  const mutation = useCreateTask();
  const idempotencyKey = useRef<string>(crypto.randomUUID());
  const [serverProblems, setServerProblems] = useState<string[]>([]);
  const {
    register,
    handleSubmit,
    watch,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<TaskFormInput, unknown, TaskFormValues>({
    resolver: zodResolver(taskFormSchema),
    defaultValues: { ...TASK_FORM_DEFAULTS },
    mode: "onBlur",
  });
  const gpu = watch("gpu");

  const onSubmit = handleSubmit(async (values) => {
    setServerProblems([]);
    try {
      const task = await mutation.mutateAsync({ submission: toSubmission(values), idempotencyKey: idempotencyKey.current });
      router.push(`/tasks/${task.id}`);
    } catch (error) {
      const apiError = toApiError(error);
      const { fields, other } = mapServerProblems(apiError.details, FIELD_NAMES);
      for (const problem of fields) setError(problem.field as keyof TaskFormInput, { message: problem.message });
      setServerProblems(other);
      // a rejected submission must not be retried under the same key with changed content
      idempotencyKey.current = crypto.randomUUID();
    }
  });

  const failure = mutation.isError ? toApiError(mutation.error) : null;
  const message = (name: keyof TaskFormInput) => errors[name]?.message as string | undefined;

  return (
    <>
      <PageHeader title="New task" description="Submit a container task. The scheduler places it on a suitable node." />
      <Card className="max-w-3xl p-4">
        <form onSubmit={onSubmit} noValidate aria-label="Submit a task" className="space-y-5">
          <div className="grid gap-4 md:grid-cols-2">
            <Field id="name" label="Name" error={message("name")}>
              <Input id="name" aria-invalid={!!errors.name} aria-describedby={errors.name ? "name-error" : undefined} {...register("name")} />
            </Field>
            <Field id="image" label="Image" hint="e.g. python:3.12-alpine (must be allowed on the agents)" error={message("image")}>
              <Input id="image" aria-invalid={!!errors.image} aria-describedby={errors.image ? "image-error" : "image-hint"} {...register("image")} />
            </Field>
          </div>
          <Field id="command" label="Command" hint="One argument per line. Leave empty to use the image's default command." error={message("command")}>
            <Textarea id="command" rows={3} {...register("command")} />
          </Field>
          <Field id="environment" label="Environment" hint="KEY=value, one per line." error={message("environment")}>
            <Textarea id="environment" rows={3} aria-invalid={!!errors.environment} {...register("environment")} />
          </Field>
          <fieldset className="grid gap-4 md:grid-cols-3">
            <legend className="mb-2 text-sm font-semibold">Resources</legend>
            <Field id="cpu_cores" label="CPU cores" error={message("cpu_cores")}>
              <Input id="cpu_cores" type="number" step="0.25" min="0.01" aria-invalid={!!errors.cpu_cores} {...register("cpu_cores")} />
            </Field>
            <Field id="memory_mib" label="Memory (MiB)" error={message("memory_mib")}>
              <Input id="memory_mib" type="number" step="1" min="16" aria-invalid={!!errors.memory_mib} {...register("memory_mib")} />
            </Field>
            <Field id="os_type" label="Operating system" error={message("os_type")}>
              <Select id="os_type" {...register("os_type")}>
                <option value="any">Any</option>
                {OS_TYPES.map((value) => (
                  <option key={value} value={value}>{titleCase(value)}</option>
                ))}
              </Select>
            </Field>
            <div className="flex items-center gap-2 md:col-span-1">
              <input id="gpu" type="checkbox" {...register("gpu")} />
              <Label htmlFor="gpu">Requires a GPU</Label>
            </div>
            <Field id="gpu_model" label="GPU model" hint="Optional; only with a GPU." error={message("gpu_model")}>
              <Input id="gpu_model" disabled={!gpu} aria-invalid={!!errors.gpu_model} {...register("gpu_model")} />
            </Field>
          </fieldset>
          <fieldset className="grid gap-4 md:grid-cols-3">
            <legend className="mb-2 text-sm font-semibold">Execution</legend>
            <Field id="timeout_seconds" label="Timeout (seconds)" error={message("timeout_seconds")}>
              <Input id="timeout_seconds" type="number" min="1" aria-invalid={!!errors.timeout_seconds} {...register("timeout_seconds")} />
            </Field>
            <Field id="max_attempts" label="Max attempts" hint="1 to 5" error={message("max_attempts")}>
              <Input id="max_attempts" type="number" min="1" max="5" aria-invalid={!!errors.max_attempts} {...register("max_attempts")} />
            </Field>
            <Field id="priority" label="Priority" hint="0 to 100; higher runs first" error={message("priority")}>
              <Input id="priority" type="number" min="0" max="100" aria-invalid={!!errors.priority} {...register("priority")} />
            </Field>
          </fieldset>
          {failure ? <ErrorState error={failure} compact /> : null}
          {serverProblems.length > 0 ? (
            <ul role="alert" className="list-disc pl-5 text-sm text-destructive">
              {serverProblems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          ) : null}
          <div className="flex gap-2">
            <Button type="submit" disabled={isSubmitting || mutation.isPending}>
              {mutation.isPending ? "Submitting..." : "Submit task"}
            </Button>
            <Button type="button" variant="ghost" onClick={() => router.push("/tasks")}>
              Cancel
            </Button>
          </div>
        </form>
      </Card>
    </>
  );
}
