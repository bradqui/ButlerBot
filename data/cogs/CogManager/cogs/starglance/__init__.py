from .starglance import Starglance


async def setup(bot):
    await bot.add_cog(Starglance(bot))
