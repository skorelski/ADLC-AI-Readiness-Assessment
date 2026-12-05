# Business capabilities: cucumber-js

Generated from 78 Gherkin features by adlc_scan.py on 2026-11-30. Review it, then commit it as `docs/CAPABILITIES.md` and link it from SECOND-BRAIN.md, so agents know what the product does and where each behaviour is specified.

## Not linked to a bounded context

| Capability | Scenarios | Rules | Why | Specified in |
|---|---:|---:|---|---|
| After hook interface | 22 | 0 |  | `features/hook_interface.feature` |
| Allow time to be faked by utilities such as sinon.useFakeTimers | 1 | 0 |  | `features/fake_time.feature` |
| Ambiguous Steps | 1 | 0 |  | `features/ambiguous_step.feature` |
| Attachments | 8 | 0 |  | `features/attachments.feature` |
| Automatically required support files for nested features | 1 | 0 | As a developer nesting feature files, I want the default required files to include any files under the features folder, So I don't have to do anything special … | `features/nested_features.feature` |
| Background | 3 | 0 | Background allows you to add some context to the scenarios in a, single feature. A Background is much like a scenario containing a, number of steps. The differ… | `features/background.feature` |
| before / after all hook interfaces | 20 | 0 | Rules:, - before / after all hooks can be synchronous, return a promise, or accept a callback | `features/before_after_all_hook_interfaces.feature` |
| before / after all hook timeouts | 4 | 0 |  | `features/before_after_all_hook_timeouts.feature` |
| Before and After Step Hooks | 6 | 0 |  | `features/before_after_step_hooks.feature` |
| Before/After All Hooks Context | 3 | 0 | It should be possible to preserve context from a BeforeAll hook, and have the context be available to the scenarios in the World | `features/before_after_all_hooks_context.feature` |
| BeforeAll/AfterAll hooks and the parallel runtime | 3 | 0 |  | `features/before_after_all_hooks_parallel.feature` |
| Colors | 4 | 0 | As a developer, I want to control when/whether the output includes colors | `features/colors.feature` |
| compilers | 1 | 0 | In order to use the JS dialect I'm most comfortable with, As a step definition implementor, I want to use any compiler to write my step definitions in | `features/require_module.feature` |
| Core feature elements execution | 4 | 0 | In order to have automated acceptance tests, As a developer, I want Cucumber to run core feature elements | `features/core.feature` |
| Core feature elements execution using direct imports | 4 | 0 | In order to have clean syntax for automated acceptance tests, As a developer, I want Cucumber to run core feature elements using direct imports | `features/direct_imports.feature` |
| custom formatter | 6 | 0 |  | `features/custom_formatter.feature` |
| data table and doc string | 2 | 0 |  | `features/data_table_and_doc_string.feature` |
| Data Tables | 4 | 0 |  | `features/data_tables.feature` |
| debug | 2 | 0 | As a Cucumber user, I want to enable debug logging, So that I can troubleshoot issues with my project | `features/debug.feature` |
| default command line arguments | 11 | 0 | In order to prevent users from having to enter the options they use every time, Users can define cucumber.js with profiles which are groups of command line arg… | `features/profiles.feature` |
| doc string | 2 | 0 |  | `features/doc_string.feature` |
| Dryrun mode | 6 | 0 | Using the `--dry-run` or `-d` flag gives you a way to quickly scan your features without actually running them | `features/dryrun_mode.feature` |
| Environment Hooks | 3 | 0 | As a developer with scenarios that share some resource (like a browser), I want setup and teardown hooks for the test run | `features/before_after_all_hooks.feature` |
| Environment Hooks | 5 | 0 |  | `features/hooks.feature` |
| Error formatting | 5 | 0 |  | `features/error_formatting.feature` |
| ES modules support | 5 | 0 | cucumber-js works with native ES modules | `features/esm.feature` |
| ESM loaders support | 3 | 0 | I want to nominate one or more loaders to use to transpile my code, So that I can write my source code in another language, As a user | `features/loaders.feature` |
| Exit | 3 | 0 | Use `--exit` to exit when the test run finishes without, waiting to the even loop to drain | `features/exit.feature` |
| Fail fast | 1 | 0 | Using the `--fail-fast` flag ends the suite after the first failure | `features/fail_fast.feature` |
| Failing steps | 8 | 0 |  | `features/failing_steps.feature` |
| Formatter options | 4 | 2 |  | `features/formatter_options.feature` |
| Formatter Paths | 3 | 0 |  | `features/formatter_paths.feature` |
| Formatters | 6 | 0 |  | `features/formatters.feature` |
| Gherkin parse failure | 3 | 0 | As a developer writing features with a gherkin parse error, I want an error message that points me to the file, So that I can quickly fix the issue and move on | `features/gherkin_parse_failure.feature` |
| Handling step errors | 1 | 0 | We should be able to correctly handle arbitrary error objects from steps, This includes objects that are not Errors or not json-serializable | `features/handling_step_errors.feature` |
| Hook Parameters | 2 | 0 |  | `features/hook_parameter.feature` |
| HTML formatter | 3 | 1 |  | `features/html_formatter.feature` |
| internationalization | 3 | 0 |  | `features/i18n.feature` |
| Invalid installations | 1 | 0 |  | `features/invalid_installation.feature` |
| Multiple Formatters | 1 | 0 |  | `features/language.feature` |
| Multiple Formatters | 1 | 0 |  | `features/multiple_formatters.feature` |
| Multiple Hooks | 1 | 0 |  | `features/multiple_hooks.feature` |
| Parameter types | 7 | 0 | Users can define their own parameter types to be used in Cucumber expressions, Custom parameter types can be used to match certain patterns, and optionally to,… | `features/parameter_types.feature` |
| Passing steps | 3 | 0 |  | `features/passing_steps.feature` |
| Paths | 1 | 0 |  | `features/paths.feature` |
| Pending steps | 3 | 0 |  | `features/pending_steps.feature` |
| Plugins | 8 | 0 |  | `features/plugins.feature` |
| Publish reports | 9 | 0 |  | `features/publish.feature` |
| Rerun Formatter | 6 | 0 | In order to allow users to easily run only the failing scenarios, Users can save the rerun formatter's output to a file and pass it as an argument on the next … | `features/rerun_formatter.feature` |
| Rerun Formatter | 1 | 0 | As a developer, I would like to be able to save my rerun results to a subfolder, So that cucumber-js give me flexibility for where I store them | `features/rerun_formatter_subfolder.feature` |
| Retry flaky tests | 18 | 1 | Using the `--retry` flag will retry failing tests for the specified number of times, Additionally using the `--retry-tag-filter` flag will re-run only tests ma… | `features/retry.feature` |
| Rule keyword | 3 | 0 |  | `features/rule.feature` |
| Running scenarios in parallel | 7 | 0 |  | `features/parallel.feature` |
| Running scenarios in parallel with custom assignment | 2 | 0 |  | `features/parallel_custom_assign.feature` |
| Running scenarios using sharding | 6 | 0 | As a developer running features, I want a way to split my test execution across multiple independent processes, So that I save time in my build pipeline | `features/sharding.feature` |
| Scenario Outlines and Examples | 6 | 0 |  | `features/scenario_outlines.feature` |
| Scope proxies | 3 | 0 |  | `features/scope_proxies.feature` |
| Set the execution order | 2 | 0 |  | `features/order.feature` |
| Skipped steps | 6 | 0 | Using this feature, a scenario can be imperatively 'skipped', For example, skipping in a `Given` step will mark the following steps of the same scenario as ski… | `features/skipped_steps.feature` |
| snippets formatter | 1 | 0 | As a developer with undefined steps, I want a formatter which just outputs the snippets, So I can copy and paste all the steps I need to implement | `features/snippets_formatter.feature` |
| Stack traces | 2 | 1 |  | `features/stack_traces.feature` |
| step definition snippets | 5 | 0 |  | `features/step_definition_snippets.feature` |
| step definition snippets custom syntax | 6 | 0 | As a developer writing my step definitions in another JS dialect, I want to be able to see step definition snippets in the language I prefer | `features/step_definition_snippets_custom_syntax.feature` |
| step definition snippets custom syntax | 4 | 0 | As a developer writing my step definitions in another JS dialect, I want to be able to see step definition snippets in the language I prefer | `features/step_definition_snippets_interfaces.feature` |
| step definition snippets i18n | 1 | 0 | As a developer writing my features in another language, I want my text snippets to reference the translation | `features/step_definition_snippets_i18n.feature` |
| Step definition timeouts | 4 | 0 |  | `features/hook_timeouts.feature` |
| Step definition timeouts | 8 | 0 |  | `features/step_definition_timeouts.feature` |
| Step Wrapper with Options | 1 | 0 | In order to be able to write more complex step definition wrappers, As a developer, I want Cucumber to provide the "options" object to the wrapping function | `features/step_wrapper_with_options.feature` |
| Strict mode | 2 | 0 | Using the `--no-strict` flag will cause cucumber to succeed even if there are, pending steps | `features/strict_mode.feature` |
| Summary Formatter | 2 | 0 | In order to get a quick overview of Cucumber test run, Developers should be able to see a high level summary of the scenarios that were executed | `features/summary_formatter.feature` |
| Tagged Hooks | 2 | 0 | As a developer running features, I want the ability to control which scenarios my hooks run for, Because not all my scenarios have the same setup and teardown | `features/tagged_hooks.feature` |
| Target specific scenarios | 6 | 0 | As a developer running features, I want an easy way to run specific scenarios by line, So that I don't waste time running my whole test suite when I don't need… | `features/target_specific_scenarios_by_line.feature` |
| Target specific scenarios | 2 | 0 | As a developer running features, I want an easy way to run specific scenarios by name, So that I don't waste time running my whole test suite when I don't need… | `features/target_specific_scenarios_by_name.feature` |
| Target specific scenarios | 5 | 0 | As a developer running features, I want an easy way to run specific scenarios by tag, So that I don't waste time running my whole test suite when I don't need … | `features/target_specific_scenarios_by_tag.feature` |
| usage formatter | 2 | 0 | As a developer with slow or unused steps, I want a formatter which just outputs the step definition usage, So I know where my bottlenecks are and what step def… | `features/usage_formatter.feature` |
| usage json formatter | 1 | 0 | As a developer, I want a formatter which just outputs the full step definition usage in a parsable format, So I can feed the usage data to other programs | `features/usage_json_formatter.feature` |
| World in Hooks | 3 | 0 |  | `features/world_in_hooks.feature` |
| World Parameters | 7 | 0 | As a developer testing multiple environments, I would like the ability to pass in parameters to the world constructor through the CLI, So I can easily switch to | `features/world_parameters.feature` |
