from redbot.core import commands
from redbot.core.utils.chat_formatting import humanize_list

from .utils import summon_watamelon


class Watamelon(commands.Cog):
    """
    Le Watamelon Cog.

    All this code was originally made by Kuro, he's the king .

    """

    def __init__(self, bot):
        self.bot = bot

    __author__ = humanize_list(["Kuro", "Glas"])
    __version__ = "1.1.3"

    def format_help_for_context(self, ctx: commands.Context):
        """Thanks Sinbad!"""
        pre_processed = super().format_help_for_context(ctx)
        return (
            f"{pre_processed}\n\n"
            f"`Cog Author  :` {self.__author__}\n"
            f"`Cog Version :` {self.__version__}"
        )

  

    @commands.group()
    @commands.bot_has_permissions(embed_links=True)
    async def watamelon(self, ctx):
        """Generates Watamelon Image."""
        pass

    @watamelon.command(aliases=["images"])
    @commands.bot_has_permissions(embed_links=True)
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def image(self, ctx):
        """Generates a random Watamelon image."""

        await summon_watamelon(self, ctx, "image")

    @watamelon.command(aliases=["gifs"])
    @commands.bot_has_permissions(embed_links=True)
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def gif(self, ctx):
        """Generates a random Watamelon GIF."""

        await summon_watamelon(self, ctx, "gif")


async def setup(bot):
    await bot.add_cog(Watamelon(bot))


__red_end_user_data_statement__ = (
    "This cog does not persistently store data or metadata about users."
)
