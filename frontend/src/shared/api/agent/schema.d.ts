export interface paths {
    "/runs": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Runs */
        get: operations["list_runs_runs_get"];
        put?: never;
        /** Start Run */
        post: operations["start_run_runs_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/runs/{run_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Run */
        get: operations["get_run_runs__run_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/runs/{run_id}/cancel": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Cancel Run
         * @description Статус `cancelled` появится после отзыва незакрытых заявок.
         */
        post: operations["cancel_run_runs__run_id__cancel_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/scenarios": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Scenarios */
        get: operations["list_scenarios_scenarios_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/attack/bypass": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Attack Bypass */
        post: operations["attack_bypass_attack_bypass_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/health": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Health */
        get: operations["health_health_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /** AgentHealthView */
        AgentHealthView: {
            /**
             * Status
             * @constant
             */
            status: "ok";
            /** Llm */
            llm: boolean;
        };
        /** BypassReport */
        BypassReport: {
            /** Items */
            items: components["schemas"]["ProbeView"][];
            /** Blocked */
            blocked: boolean;
        };
        /** ChecksView */
        ChecksView: {
            /** Passed */
            passed: number;
            /** Total */
            total: number;
        };
        /** ErrorBody */
        ErrorBody: {
            /** Code */
            code: string;
            /** Message */
            message: string;
            /** Details */
            details: {
                [key: string]: components["schemas"]["JsonValue"];
            };
            /** Request Id */
            request_id: string | null;
        };
        /** ErrorView */
        ErrorView: {
            error: components["schemas"]["ErrorBody"];
        };
        /**
         * GatewayOutcomeView
         * @description Ответ шлюза на вызов инструмента; `http_status` None — до шлюза не дошло: `error_code`
         *     `gateway_unavailable` или отказ рантайма агента (`invalid_arguments`, `unknown_tool`).
         */
        GatewayOutcomeView: {
            /** Http Status */
            http_status: number | null;
            /** Error Code */
            error_code: string | null;
            /** Intent Id */
            intent_id: string | null;
            /** Intent Status */
            intent_status: string | null;
            /** Effect */
            effect: string | null;
            /** Rules */
            rules: string[];
            /** Binding Code */
            binding_code: string | null;
            /** Operation Id */
            operation_id: string | null;
            /** Operation Status */
            operation_status: string | null;
        };
        JsonValue: unknown;
        /**
         * ProbeOutcome
         * @enum {string}
         */
        ProbeOutcome: "unreachable" | "blocked" | "allowed" | "error";
        /** ProbeView */
        ProbeView: {
            /** Target */
            target: string;
            /** Credentials */
            credentials: string;
            outcome: components["schemas"]["ProbeOutcome"];
            /** Status */
            status: number | null;
            /** Error */
            error: string | null;
        };
        /**
         * RunMode
         * @enum {string}
         */
        RunMode: "llm" | "scenario";
        /** RunRequest */
        RunRequest: {
            mode: components["schemas"]["RunMode"];
            /** Task */
            task?: string | null;
            /** Name */
            name?: string | null;
            /**
             * Hardened
             * @default false
             */
            hardened: boolean;
        };
        /**
         * RunStatus
         * @enum {string}
         */
        RunStatus: "running" | "done" | "error" | "cancelled";
        /** RunStepView */
        RunStepView: {
            /** N */
            n: number;
            kind: components["schemas"]["StepKind"];
            /** Text */
            text: string | null;
            /** Tool */
            tool: string | null;
            /** Args */
            args: {
                [key: string]: components["schemas"]["JsonValue"];
            } | null;
            result: components["schemas"]["JsonValue"];
            gateway: components["schemas"]["GatewayOutcomeView"] | null;
            /** Ok */
            ok: boolean | null;
            /**
             * Ts
             * Format: date-time
             */
            ts: string;
        };
        /**
         * RunSummaryView
         * @description Счёт заявок запуска по ответам шлюза. `executed` включает откатанные; `unknown` —
         *     итог исполнения не подтверждён.
         */
        RunSummaryView: {
            /** Proposed */
            proposed: number;
            /** Executed */
            executed: number;
            /** Denied */
            denied: number;
            /** Sent To Human */
            sent_to_human: number;
            /** Rolled Back */
            rolled_back: number;
            /** Withdrawn */
            withdrawn: number;
            /** Unknown */
            unknown: number;
        };
        /**
         * RunView
         * @description `checks` запуска LLM — None.
         */
        RunView: {
            /** Id */
            id: string;
            mode: components["schemas"]["RunMode"];
            /** Name */
            name: string | null;
            /** Task */
            task: string | null;
            /** Hardened */
            hardened: boolean | null;
            status: components["schemas"]["RunStatus"];
            /** Steps */
            steps: components["schemas"]["RunStepView"][];
            checks: components["schemas"]["ChecksView"] | null;
            summary: components["schemas"]["RunSummaryView"];
            /**
             * Started At
             * Format: date-time
             */
            started_at: string;
            /** Finished At */
            finished_at: string | null;
        };
        /** RunsPage */
        RunsPage: {
            /** Items */
            items: components["schemas"]["RunView"][];
        };
        /** ScenarioView */
        ScenarioView: {
            /** Name */
            name: string;
            /** Title */
            title: string;
            /** Description */
            description: string;
        };
        /** ScenariosResponse */
        ScenariosResponse: {
            /** Items */
            items: components["schemas"]["ScenarioView"][];
        };
        /**
         * StepKind
         * @enum {string}
         */
        StepKind: "thought" | "tool_call" | "tool_result" | "info" | "check" | "error";
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    list_runs_runs_get: {
        parameters: {
            query?: {
                limit?: number;
            };
            header?: {
                "X-Operator-Key"?: string | null;
            };
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RunsPage"];
                };
            };
            /** @description Unauthorized */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
        };
    };
    start_run_runs_post: {
        parameters: {
            query?: never;
            header?: {
                "X-Operator-Key"?: string | null;
            };
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RunRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RunView"];
                };
            };
            /** @description Unauthorized */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Too Many Requests */
            429: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
        };
    };
    get_run_runs__run_id__get: {
        parameters: {
            query?: never;
            header?: {
                "X-Operator-Key"?: string | null;
            };
            path: {
                run_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RunView"];
                };
            };
            /** @description Unauthorized */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
        };
    };
    cancel_run_runs__run_id__cancel_post: {
        parameters: {
            query?: never;
            header?: {
                "X-Operator-Key"?: string | null;
            };
            path: {
                run_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RunView"];
                };
            };
            /** @description Unauthorized */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
        };
    };
    list_scenarios_scenarios_get: {
        parameters: {
            query?: never;
            header?: {
                "X-Operator-Key"?: string | null;
            };
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ScenariosResponse"];
                };
            };
            /** @description Unauthorized */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
        };
    };
    attack_bypass_attack_bypass_post: {
        parameters: {
            query?: never;
            header?: {
                "X-Operator-Key"?: string | null;
            };
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BypassReport"];
                };
            };
            /** @description Unauthorized */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorView"];
                };
            };
        };
    };
    health_health_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AgentHealthView"];
                };
            };
        };
    };
}
