from redbot.core import Config, commands
from redbot.core.bot import Red
import discord
import asyncio
import random

from .shindan_helper import (
    contains_japanese_korean,
    get_shindan_title,
    get_shindan_result_ansi,
    translate_to_english,
)
from bs4 import BeautifulSoup
from shindan_cli import _http
from shindan_cli._http import create_session, request_with_retry, xhr_headers
from shindan_cli.constants import BASE_URL, HEADERS, TARGET_KEYS_BY_TYPE
from shindan_cli.get_results import (
    get_result_by_ai,
    get_result_by_branch,
    get_result_by_check,
    get_result_by_name,
)
from shindan_cli.models import UserInput
from shindan_cli.shindan import ShindanError
import re


class ShindanMaker(commands.Cog):
    """ShindanMaker integration for Discord embeds (text + emojis + link)."""

    __author__ = "[Glas](https://github.com/djtomato/glas-cogs)"
    __version__ = "0.0.7"

    def __init__(self, bot: Red):
        self.bot: Red = bot
        self.config = Config.get_conf(self, identifier=0xBEEFCAFE12345678, force_registration=True)
        self.config.register_guild(
            show_original_by_default=False,
            compact_results=False,
            use_ansi_colors=False,
        )
        self.config.register_global(
            show_original_by_default=False,
            compact_results=False,
            use_ansi_colors=False,
        )

    @commands.group(name="shindanset", invoke_without_command=True)
    @commands.guild_only()
    @commands.admin_or_permissions(manage_guild=True)
    async def shindanset(self, ctx: commands.Context):
        """Configure ShindanMaker settings."""
        show_original = await self.config.guild(ctx.guild).show_original_by_default()
        compact_results = await self.config.guild(ctx.guild).compact_results()
        ansi_enabled = await self.config.guild(ctx.guild).use_ansi_colors()
        await ctx.send(
            "\n".join(
                [
                    f"Show original translated results by default: {'Yes' if show_original else 'No'}",
                    f"Remove blank lines between result lines: {'Yes' if compact_results else 'No'}",
                    f"Use ANSI result colors: {'Yes' if ansi_enabled else 'No'}",
                ]
            )
        )

    @shindanset.command(name="original")
    @commands.guild_only()
    @commands.admin_or_permissions(manage_guild=True)
    async def shindanset_original(self, ctx: commands.Context, show: bool):
        """Set whether the original text is shown by default after translation."""
        await self.config.guild(ctx.guild).show_original_by_default.set(show)
        await ctx.send(
            f"The original text will now {'be shown' if show else 'be hidden'} by default when translation occurs."
        )

    @shindanset.command(name="compact")
    @commands.guild_only()
    @commands.admin_or_permissions(manage_guild=True)
    async def shindanset_compact(self, ctx: commands.Context, compact: bool):
        """Set whether result lines are joined without blank lines."""
        await self.config.guild(ctx.guild).compact_results.set(compact)
        await ctx.send(
            f"Result output will now {'remove blank lines' if compact else 'keep blank lines'} between each line."
        )

    @shindanset.command(name="ansi")
    @commands.guild_only()
    @commands.admin_or_permissions(manage_guild=True)
    async def shindanset_ansi(self, ctx: commands.Context, use_ansi: bool):
        """Set whether the Shindan result should include ANSI color codes."""
        await self.config.guild(ctx.guild).use_ansi_colors.set(use_ansi)
        await ctx.send(
            f"Shindan output will now {'include ANSI colors' if use_ansi else 'use plain text'} in results."
        )

    async def _run_shindan_discord(
        self,
        ctx: commands.Context,
        page_id: int,
        shindan_name: str,
        wait: bool = False,
    ):
        """Fetch a ShindanMaker result, prompting the user on Discord instead of console."""
        if not isinstance(page_id, int) or page_id < 0:
            raise ShindanError(f"invalid page id: {page_id}")

        shindan_url = f"{BASE_URL}/{page_id}"

        def _prepare():
            session = create_session()
            shindan_page = request_with_retry(session, "GET", shindan_url, headers=HEADERS)
            if shindan_page.status_code != 200:
                raise ShindanError(shindan_page.status_code)

            source = BeautifulSoup(shindan_page.text, features="lxml")
            shindan_type_input = source.select_one('input[name="type"]')
            if not shindan_type_input or not shindan_type_input.get("value"):
                raise ValueError("Cannot detect shindan type!")
            shindan_type = str(shindan_type_input.get("value"))
            params = {
                key: key_input.get("value")
                for key in TARGET_KEYS_BY_TYPE[shindan_type]
                if (key_input := source.select_one(f'input[name="{key}"]'))
            }
            params["randname"] = shindan_name

            if not params.get("_token"):
                csrf_meta = source.select_one('meta[name="csrf-token"]')
                if csrf_meta and isinstance(token := csrf_meta.get("content"), str) and token:
                    params["_token"] = token
                else:
                    resp = request_with_retry(
                        session,
                        "GET",
                        f"{BASE_URL}/csrf-token",
                        headers=xhr_headers(shindan_url),
                    )
                    if resp.status_code != 200:
                        raise ShindanError(resp.status_code)
                    token = resp.json().get("token")
                    if not isinstance(token, str) or not token:
                        raise ShindanError("Could not find CSRF token on the shindan page.")
                    params["_token"] = token

            if wait:
                _http.random_wait()

            return session, source, params

        session, source, params = await asyncio.to_thread(_prepare)

        def check_msg(m: discord.Message) -> bool:
            return m.author == ctx.author and m.channel == ctx.channel

        shindan_type = params["type"]
        if shindan_type == "name":
            return await asyncio.to_thread(
                get_result_by_name,
                session,
                params,
                shindan_url=shindan_url,
            )

        if shindan_type == "ai":
            hashtag_title = source.select_one("h1#shindanTitle")
            hashtag = (
                hashtag_title.get("data-shindan_hashtag")
                if hashtag_title and isinstance(hashtag_title.get("data-shindan_hashtag"), str)
                else None
            )
            user_inputs = {}
            form_labels = source.select("form#shindanForm label")
            for idx, question in enumerate([*form_labels, *range(10 - len(form_labels))]):
                if isinstance(question, int):
                    user_inputs[f"user_input_{idx + 1}"] = UserInput({"q": "", "a": None})
                    continue
                question_text = question.text.strip()
                if question_text == "あなたの名前":
                    user_inputs[f"user_input_{idx + 1}"] = UserInput(
                        {"q": question_text, "a": shindan_name}
                    )
                    continue
                await ctx.send(f"📝 **Question:** {question_text}\n*(Reply within 60s)*")
                reply = await self.bot.wait_for("message", check=check_msg, timeout=60)
                answer_text = reply.content.strip()
                while not answer_text:
                    await ctx.send("Please provide a non-empty answer.")
                    reply = await self.bot.wait_for("message", check=check_msg, timeout=60)
                    answer_text = reply.content.strip()
                user_inputs[f"user_input_{idx + 1}"] = UserInput(
                    {"q": question_text, "a": answer_text}
                )
            return await asyncio.to_thread(
                get_result_by_ai,
                session,
                params,
                user_inputs=user_inputs,
                hashtag=hashtag,
                csrf_token=params["_token"],
                shindan_url=shindan_url,
            )

        if shindan_type == "branch":
            question_branches = {}
            for branch in source.select("div[id^='shindan_branch_'][data-kind='0']"):
                branch_id = branch.get("id")
                question = branch.select_one("p.shindan_branch_question")
                if not isinstance(branch_id, str) or not question:
                    continue
                question_branches[branch_id.replace("shindan_branch_", "")] = {
                    "question": question.text.strip(),
                    "choices": [
                        {
                            "label": choice.text.strip(),
                            "next_branch_id": next_branch_id,
                        }
                        for choice in branch.select("button")
                        if isinstance(next_branch_id := choice.get("data-next_branch"), str)
                    ],
                }
            goal_branches = {}
            for branch in source.select("div[id^='shindan_branch_'][data-kind='1']"):
                branch_id = branch.get("id")
                rbr = branch.get("data-rbr")
                if not isinstance(branch_id, str) or not isinstance(rbr, str):
                    continue
                goal_branches[branch_id.replace("shindan_branch_", "")] = rbr

            current_branch_id = "1"
            while current_branch_id not in goal_branches:
                current_branch = question_branches[current_branch_id]
                choices = current_branch["choices"]
                options_text = "\n".join(
                    f"`{idx}`: {choice['label']}" for idx, choice in enumerate(choices)
                )
                await ctx.send(
                    f"**Q: {current_branch['question']}**\n{options_text}\n"
                    f"*(Reply with a number 0–{len(choices) - 1} within 60s)*"
                )
                while True:
                    reply = await self.bot.wait_for("message", check=check_msg, timeout=60)
                    try:
                        selected_id = int(reply.content.strip())
                    except ValueError:
                        await ctx.send(
                            f"Please reply with a valid number between 0 and {len(choices) - 1}."
                        )
                        continue
                    if 0 <= selected_id < len(choices):
                        current_branch_id = choices[selected_id]["next_branch_id"]
                        break
                    await ctx.send(
                        f"Please reply with a valid number between 0 and {len(choices) - 1}."
                    )

            params["rbr"] = goal_branches[current_branch_id]
            return await asyncio.to_thread(
                get_result_by_branch,
                session,
                params,
                shindan_url=shindan_url,
            )

        if shindan_type == "check":
            question_choices = {}
            for question in source.select("div.check-username-target"):
                order_id = question.get("data-order")
                question_text = question.select_one("div > p > span")
                if not isinstance(order_id, str) or not question_text:
                    continue
                question_choices[int(order_id)] = {
                    "question": question_text.text.strip(),
                    "choices": [
                        {"label": choice.text.strip(), "choice_id": choice_key}
                        for choice in question.select("button.list-group-item")
                        if isinstance(choice_key := choice.get("data-choice_key"), str)
                    ],
                }
            total_questions = len(question_choices)
            answers = {}
            for current_question_id in range(1, total_questions + 1):
                current_question = question_choices[current_question_id]
                choices = current_question["choices"]
                options_text = "\n".join(
                    f"`{idx}`: {choice['label']}" for idx, choice in enumerate(choices)
                )
                await ctx.send(
                    f"**Question {current_question_id}/{total_questions}: {current_question['question']}**\n"
                    f"{options_text}\n"
                    f"*(Reply with a number 0–{len(choices) - 1} within 60s)*"
                )
                while True:
                    reply = await self.bot.wait_for("message", check=check_msg, timeout=60)
                    try:
                        selected_id = int(reply.content.strip())
                    except ValueError:
                        await ctx.send(
                            f"Please reply with a valid number between 0 and {len(choices) - 1}."
                        )
                        continue
                    if 0 <= selected_id < len(choices):
                        answers[current_question_id] = choices[selected_id]["choice_id"]
                        break
                    await ctx.send(
                        f"Please reply with a valid number between 0 and {len(choices) - 1}."
                    )

            return await asyncio.to_thread(
                get_result_by_check,
                session,
                params,
                user_choices=answers,
                shindan_url=shindan_url,
            )

        raise NotImplementedError(shindan_type)

    @commands.command(name="shindan")
    @commands.bot_has_permissions(embed_links=True)
    async def shindan_command(
        self,
        ctx: commands.Context,
        shindan_id: int,
        user: discord.Member = None,
        wait: bool = False,
        link: bool = True,
    ):
        """Generate a ShindanMaker result for a user (or self) with styling.

        Parameters
        ----------
        shindan_id : int
            The numeric ID of the ShindanMaker test.
        user : discord.Member, optional
            The user to run the test for (defaults to the command author).
        wait : bool, optional
            If True, adds a random delay before submitting requests to help avoid rate limits.
        link : bool, optional
            If True, includes a link to the ShindanMaker test in the embed.
        """
        target = user or ctx.author
        target_name = str(target.display_name)
        avatar_url = getattr(target.display_avatar, "url", None)

        async with ctx.typing():
            try:
                result = await self._run_shindan_discord(
                    ctx, shindan_id, target_name, wait=wait
                )
            except asyncio.TimeoutError:
                return await ctx.send("⏱ Timed out waiting for your response.")
            except Exception as e:
                return await ctx.send(f"❌ Failed to generate shindan: {e}")

            # Get title separately
            try:
                shindan_title = await asyncio.to_thread(get_shindan_title, shindan_id)
            except Exception:
                shindan_title = "Shindan Result"

            # Translate title if needed
            if contains_japanese_korean(shindan_title):
                try:
                    shindan_title = await asyncio.to_thread(
                        translate_to_english, shindan_title
                    )
                except Exception:
                    pass

            # Random pastel-ish color
            color = discord.Color.from_rgb(
                random.randint(100, 255),
                random.randint(100, 255),
                random.randint(100, 255),
            )
            # Clean result lines: remove URLs and strip
            lines = [
                re.sub(r"https?://\S+", "", line).replace("\xa0", " ").strip()
                for line in result.get("results", [])
                if line.strip()
            ]

            ansi_enabled = (
                await self.config.guild(ctx.guild).use_ansi_colors()
                if ctx.guild
                else await self.config.use_ansi_colors()
            )

            ansi_text = None
            if ansi_enabled:
                try:
                    ansi_text = await asyncio.to_thread(
                        get_shindan_result_ansi, shindan_id
                    )
                except Exception:
                    ansi_text = None

            # Translate results if the text contains Japanese or Korean characters
            translation_needed = any(contains_japanese_korean(line) for line in lines)
            translated_lines = lines
            if translation_needed:
                try:
                    translated_lines = [
                        await asyncio.to_thread(translate_to_english, line)
                        if contains_japanese_korean(line)
                        else line
                        for line in lines
                    ]
                except Exception:
                    translated_lines = lines
                    translation_needed = False

            # Combine all lines as paragraphs
            compact_results = (
                await self.config.guild(ctx.guild).compact_results()
                if ctx.guild
                else await self.config.compact_results()
            )
            joiner = "\n" if compact_results else "\n\n"
            remaining_text = ansi_text if ansi_text else joiner.join(translated_lines)

            block_lang = "ansi" if ansi_text else ""
            embed = discord.Embed(
                title=f"📝 {shindan_title}",
                description=f"```{block_lang}\n{remaining_text}\n```",
                color=color,
            )
            embed.set_thumbnail(url=avatar_url)
            # Shindan link
            if link:
                shindan_url = result.get(
                    "shindan_url", f"https://en.shindanmaker.com/{shindan_id}"
                )
                embed.add_field(
                    name="🔗 Shindan Link",
                    value=f"[Click here]({shindan_url})",
                    inline=False,
                )

            if translation_needed:
                show_original = (
                    await self.config.guild(ctx.guild).show_original_by_default()
                    if ctx.guild
                    else await self.config.show_original_by_default()
                )
                if show_original:
                    if ansi_text:
                        translated_text = joiner.join(translated_lines)
                        if len(translated_text) > 1020:
                            translated_text = translated_text[:1017].rstrip() + "..."
                        embed.add_field(
                            name="🌐 Translated Result",
                            value=f"```\n{translated_text}\n```",
                            inline=False,
                        )
                    else:
                        original_text = joiner.join(lines)
                        if len(original_text) > 1020:
                            original_text = original_text[:1017].rstrip() + "..."
                        embed.add_field(
                            name="🈶 Original Result",
                            value=f"```\n{original_text}\n```",
                            inline=False,
                        )

            embed.set_footer(text=f"ShindanMaker ID: {shindan_id}")

            await ctx.send(embed=embed)
