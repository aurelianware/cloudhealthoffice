using CloudHealthOffice.Infrastructure.Extensions;

namespace CloudHealthOffice.Infrastructure.Tests
{
    public class ChoSwaggerSchemaIdsTests
    {
        [Fact]
        public void FirstTypeKeepsTheDefaultId_LaterSameNamedTypeIsQualified()
        {
            var select = ChoSwaggerSchemaIds.Create();

            select(typeof(SchemaIdFixtures.First.Widget)).Should().Be("Widget");
            select(typeof(SchemaIdFixtures.Second.Widget)).Should().Be("CloudHealthOfficeInfrastructureTestsSchemaIdFixturesSecondWidget");
            // Stable on repeat calls, as Swashbuckle asks more than once.
            select(typeof(SchemaIdFixtures.First.Widget)).Should().Be("Widget");
            select(typeof(SchemaIdFixtures.Second.Widget)).Should().Be("CloudHealthOfficeInfrastructureTestsSchemaIdFixturesSecondWidget");
        }

        [Fact]
        public void GenericsAndArraysFollowSwashbuckleDefault()
        {
            var select = ChoSwaggerSchemaIds.Create();

            select(typeof(List<SchemaIdFixtures.First.Widget>)).Should().Be("WidgetList");
            select(typeof(Dictionary<string, int>)).Should().Be("StringInt32Dictionary");
            select(typeof(SchemaIdFixtures.First.Widget[])).Should().Be("WidgetArray");
        }
    }
}

namespace CloudHealthOffice.Infrastructure.Tests.SchemaIdFixtures.First
{
    public sealed class Widget { }
}

namespace CloudHealthOffice.Infrastructure.Tests.SchemaIdFixtures.Second
{
    public sealed class Widget { }
}
