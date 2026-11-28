import type { TaskFormValues } from "@/lib/schemas";
import type { TaskSubmission } from "@/services/api";

export const TASK_FORM_DEFAULTS = {
  name: "",
  image: "",
  command: "",
  environment: "",
  cpu_cores: 1,
  memory_mib: 512,
  gpu: false,
  gpu_model: "",
  os_type: "any",
  timeout_seconds: 3600,
  max_attempts: 1,
  priority: 0,
} as const;

function lines(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
}

/** One argument per line becomes the argv list; blank means "use the image's own command". */
export function parseCommand(text: string): string[] | null {
  const parts = lines(text);
  return parts.length > 0 ? parts : null;
}

/** KEY=value per line. */
export function parseEnvironment(text: string): Record<string, string> {
  const result: Record<string, string> = {};
  for (const line of lines(text)) {
    const separator = line.indexOf("=");
    if (separator > 0) result[line.slice(0, separator)] = line.slice(separator + 1);
  }
  return result;
}

export function toSubmission(values: TaskFormValues): TaskSubmission {
  return {
    name: values.name,
    image: values.image,
    command: parseCommand(values.command),
    environment: parseEnvironment(values.environment),
    required_resources: {
      cpu_cores: values.cpu_cores,
      memory_mib: values.memory_mib,
      gpu: values.gpu,
      gpu_model: values.gpu && values.gpu_model ? values.gpu_model : null,
      os_type: values.os_type === "any" ? null : values.os_type,
    },
    timeout_seconds: values.timeout_seconds,
    max_attempts: values.max_attempts,
    priority: values.priority,
  };
}

const FIELD_ALIASES: Record<string, string> = {
  "required_resources.cpu_cores": "cpu_cores",
  "required_resources.memory_mib": "memory_mib",
  "required_resources.gpu": "gpu",
  "required_resources.gpu_model": "gpu_model",
  "required_resources.os_type": "os_type",
};

export interface FieldProblem {
  field: string;
  message: string;
}

/** Coordinator validation details ({field, problem}) mapped onto form field names. */
export function mapServerProblems(details: unknown, known: readonly string[]): { fields: FieldProblem[]; other: string[] } {
  const fields: FieldProblem[] = [];
  const other: string[] = [];
  if (!Array.isArray(details)) return { fields, other };
  for (const item of details) {
    if (typeof item !== "object" || item === null) continue;
    const { field, problem } = item as { field?: unknown; problem?: unknown };
    if (typeof problem !== "string") continue;
    const name = typeof field === "string" ? (FIELD_ALIASES[field] ?? field) : "";
    if (known.includes(name)) fields.push({ field: name, message: problem });
    else other.push(typeof field === "string" ? `${field}: ${problem}` : problem);
  }
  return { fields, other };
}
